#if UNITY_EDITOR
using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEditor.TestTools.TestRunner.Api;
using UnityEngine;
using UnityEngine.SceneManagement;

namespace CodeAgent.Editor
{
    [InitializeOnLoad]
    internal static class CodeAgentBridge
    {
        private const string Prefix = "http://127.0.0.1:47831/";
        private const int MaxBodyBytes = 64 * 1024;
        private const string TokenKey = "CodeAgent.Bridge.Token";
        private static readonly ConcurrentQueue<Pending> Queue = new ConcurrentQueue<Pending>();
        private static HttpListener listener;
        private static CancellationTokenSource cancellation;
        private static string token;

        private sealed class Pending
        {
            public string Id;
            public string Command;
            public string Arguments;
            public TaskCompletionSource<string> Completion;
        }

        [Serializable] private sealed class Request
        {
            public string id;
            public string command;
            public string arguments;
            public bool approved;
        }

        [Serializable] private sealed class Response
        {
            public string id;
            public bool ok;
            public string result;
            public string error;
        }

        static CodeAgentBridge()
        {
            token = EditorPrefs.GetString(TokenKey, "");
            if (string.IsNullOrEmpty(token))
            {
                var bytes = new byte[32];
                using (var rng = RandomNumberGenerator.Create()) rng.GetBytes(bytes);
                token = Convert.ToBase64String(bytes);
                EditorPrefs.SetString(TokenKey, token);
            }
            EditorApplication.update += Pump;
            EditorApplication.quitting += Stop;
            Start();
        }

        private static void Start()
        {
            try
            {
                listener = new HttpListener();
                listener.Prefixes.Add(Prefix);
                listener.Start();
                cancellation = new CancellationTokenSource();
                Task.Run(() => Listen(cancellation.Token));
                Debug.Log("[CodeAgent] Unity Editor bridge listening on " + Prefix);
            }
            catch (Exception ex)
            {
                Debug.LogError("[CodeAgent] Could not start local bridge: " + ex.Message);
                Stop();
            }
        }

        private static async Task Listen(CancellationToken ct)
        {
            while (!ct.IsCancellationRequested && listener != null && listener.IsListening)
            {
                HttpListenerContext context;
                try { context = await listener.GetContextAsync().ConfigureAwait(false); }
                catch (Exception) { break; }
                _ = Task.Run(() => Handle(context), ct);
            }
        }

        private static async Task Handle(HttpListenerContext context)
        {
            try
            {
                if (!IPAddress.IsLoopback(context.Request.RemoteEndPoint.Address))
                {
                    context.Response.StatusCode = 403;
                    return;
                }
                var supplied = context.Request.Headers["Authorization"] ?? "";
                if (!FixedEquals(supplied, "Bearer " + token))
                {
                    context.Response.StatusCode = 401;
                    return;
                }
                context.Response.Headers["Cache-Control"] = "no-store";
                context.Response.Headers["X-Content-Type-Options"] = "nosniff";
                if (context.Request.HttpMethod == "GET" && context.Request.Url.AbsolutePath == "/v1/health")
                {
                    await Write(context, JsonUtility.ToJson(new Response {
                        id = "", ok = true, result = "{\"adapter\":\"unity\",\"version\":\"1.0.0\",\"capabilities\":[\"hierarchy\",\"selection\",\"inspector\",\"scene\",\"playmode\",\"tests\",\"build\"]}"
                    }));
                    return;
                }
                if (context.Request.HttpMethod != "POST" || context.Request.Url.AbsolutePath != "/v1/command")
                {
                    context.Response.StatusCode = 404;
                    return;
                }
                if (context.Request.ContentLength64 > MaxBodyBytes)
                {
                    context.Response.StatusCode = 413;
                    return;
                }
                string body;
                using (var reader = new StreamReader(context.Request.InputStream, context.Request.ContentEncoding))
                    body = await reader.ReadToEndAsync().ConfigureAwait(false);
                if (Encoding.UTF8.GetByteCount(body) > MaxBodyBytes)
                {
                    context.Response.StatusCode = 413;
                    return;
                }
                var request = JsonUtility.FromJson<Request>(body);
                if (request == null || string.IsNullOrWhiteSpace(request.id) || string.IsNullOrWhiteSpace(request.command))
                {
                    context.Response.StatusCode = 400;
                    return;
                }
                var pending = new Pending {
                    Id = request.id, Command = request.command, Arguments = request.arguments ?? "{}",
                    Completion = new TaskCompletionSource<string>(TaskCreationOptions.RunContinuationsAsynchronously)
                };
                Queue.Enqueue(pending);
                var completed = await Task.WhenAny(pending.Completion.Task, Task.Delay(TimeSpan.FromSeconds(45))).ConfigureAwait(false);
                if (completed != pending.Completion.Task)
                {
                    await Write(context, JsonUtility.ToJson(new Response { id = request.id, ok = false, error = "Unity Editor main-thread operation timed out." }));
                    return;
                }
                await Write(context, pending.Completion.Task.Result);
            }
            catch (Exception ex)
            {
                try { context.Response.StatusCode = 500; await Write(context, JsonUtility.ToJson(new Response { ok = false, error = ex.Message })); }
                catch { }
            }
        }

        private static async Task Write(HttpListenerContext context, string json)
        {
            var bytes = Encoding.UTF8.GetBytes(json);
            context.Response.ContentType = "application/json; charset=utf-8";
            context.Response.ContentLength64 = bytes.Length;
            await context.Response.OutputStream.WriteAsync(bytes, 0, bytes.Length).ConfigureAwait(false);
            context.Response.Close();
        }

        private static void Pump()
        {
            while (Queue.TryDequeue(out var item))
            {
                try
                {
                    var result = Execute(item.Command, item.Arguments);
                    item.Completion.TrySetResult(JsonUtility.ToJson(new Response { id = item.Id, ok = true, result = result }));
                }
                catch (Exception ex)
                {
                    item.Completion.TrySetResult(JsonUtility.ToJson(new Response { id = item.Id, ok = false, error = ex.Message }));
                }
            }
        }

        private static string Execute(string command, string raw)
        {
            switch (command)
            {
                case "unity.status":
                    return JsonUtility.ToJson(new Status {
                        project = Application.dataPath, unityVersion = Application.unityVersion,
                        isPlaying = EditorApplication.isPlaying, isCompiling = EditorApplication.isCompiling,
                        activeScene = SceneManager.GetActiveScene().path
                    });
                case "unity.hierarchy.list":
                    return Hierarchy();
                case "unity.selection.get":
                    return SelectionJson();
                case "unity.inspector.get":
                    return InspectorJson();
                case "unity.inspector.set":
                    RequireApproval("Changing Inspector values");
                    return SetInspectorValue(raw);
                case "unity.scene.open":
                    RequireApproval("Opening a scene");
                    return OpenScene(raw);
                case "unity.selection.set":
                    RequireApproval("Changing editor selection");
                    return SetSelection(raw);
                case "unity.gameobject.create":
                    RequireApproval("Creating a GameObject");
                    return CreateGameObject(raw);
                case "unity.gameobject.delete":
                    RequireApproval("Deleting a GameObject");
                    return DeleteSelection();
                case "unity.scene.save":
                    RequireApproval("Saving the active scene");
                    if (!EditorSceneManager.SaveScene(SceneManager.GetActiveScene())) throw new InvalidOperationException("Unity failed to save the active scene.");
                    return "{\"saved\":true}";
                case "unity.playmode.set":
                    RequireApproval("Changing Play Mode");
                    var mode = JsonUtility.FromJson<PlayModeArgs>(raw);
                    EditorApplication.isPlaying = mode != null && mode.playing;
                    return "{\"accepted\":true}";
                case "unity.tests.run":
                    RequireApproval("Running Unity tests");
                    var filter = JsonUtility.FromJson<TestArgs>(raw) ?? new TestArgs();
                    var runner = ScriptableObject.CreateInstance<TestRunnerApi>();
                    runner.Execute(new ExecutionSettings(new Filter { testMode = filter.editMode ? TestMode.EditMode : TestMode.PlayMode }));
                    return "{\"started\":true}";
                case "unity.build.player":
                    RequireApproval("Building a Unity player");
                    return BuildPlayer(raw);
                default:
                    throw new ArgumentException("Unsupported Unity command: " + command);
            }
        }

        [Serializable] private sealed class Status { public string project; public string unityVersion; public bool isPlaying; public bool isCompiling; public string activeScene; }
        [Serializable] private sealed class PlayModeArgs { public bool playing; }
        [Serializable] private sealed class TestArgs { public bool editMode = true; }
        [Serializable] private sealed class CreateArgs { public string name = "GameObject"; public string parent = ""; }
        [Serializable] private sealed class SelectionArgs { public string[] globalIds; }

        private static string Hierarchy()
        {
            var rows = new List<string>();
            foreach (var root in SceneManager.GetActiveScene().GetRootGameObjects()) AddTree(root.transform, rows, 0);
            return "[" + string.Join(",", rows) + "]";
        }
        private static void AddTree(Transform t, List<string> rows, int depth)
        {
            rows.Add("{\"name\":" + JsonUtility.ToJson(new NameValue { value = t.name }).Replace("{\"value\":", "").TrimEnd('}') +
                ",\"depth\":" + depth + ",\"instanceId\":" + t.gameObject.GetInstanceID() + "}");
            for (var i = 0; i < t.childCount; i++) AddTree(t.GetChild(i), rows, depth + 1);
        }
        [Serializable] private sealed class NameValue { public string value; }

        [Serializable] private sealed class InspectorField { public string component; public string property; public string type; public string value; }
        [Serializable] private sealed class InspectorSnapshot { public string selected; public string[] components; public InspectorField[] fields; }
        private static string InspectorJson()
        {
            var go = Selection.activeGameObject;
            if (go == null) return JsonUtility.ToJson(new InspectorSnapshot { selected = "", components = new string[0], fields = new InspectorField[0] });
            var componentNames = new List<string>();
            var fields = new List<InspectorField>();
            foreach (var component in go.GetComponents<Component>())
            {
                if (component == null) continue;
                var typeName = component.GetType().FullName;
                componentNames.Add(typeName);
                var serialized = new SerializedObject(component);
                var property = serialized.GetIterator();
                var enterChildren = true;
                while (property.NextVisible(enterChildren) && fields.Count < 500)
                {
                    enterChildren = false;
                    if (property.name == "m_Script") continue;
                    var value = "";
                    switch (property.propertyType)
                    {
                        case SerializedPropertyType.Integer: value = property.longValue.ToString(); break;
                        case SerializedPropertyType.Boolean: value = property.boolValue.ToString(); break;
                        case SerializedPropertyType.Float: value = property.doubleValue.ToString(System.Globalization.CultureInfo.InvariantCulture); break;
                        case SerializedPropertyType.String: value = property.stringValue; break;
                        case SerializedPropertyType.Enum: value = property.enumDisplayNames.Length > property.enumValueIndex && property.enumValueIndex >= 0 ? property.enumDisplayNames[property.enumValueIndex] : property.enumValueIndex.ToString(); break;
                        case SerializedPropertyType.ObjectReference: value = property.objectReferenceValue != null ? property.objectReferenceValue.name : ""; break;
                        case SerializedPropertyType.Vector2: value = property.vector2Value.ToString(); break;
                        case SerializedPropertyType.Vector3: value = property.vector3Value.ToString(); break;
                        case SerializedPropertyType.Color: value = property.colorValue.ToString(); break;
                        default: value = "<" + property.propertyType + ">"; break;
                    }
                    fields.Add(new InspectorField { component = typeName, property = property.propertyPath, type = property.propertyType.ToString(), value = value });
                }
            }
            return JsonUtility.ToJson(new InspectorSnapshot { selected = go.name, components = componentNames.ToArray(), fields = fields.ToArray() });
        }

        [Serializable] private sealed class InspectorSetArgs { public string componentType; public string propertyPath; public string value; }
        private static string SetInspectorValue(string raw)
        {
            var args = JsonUtility.FromJson<InspectorSetArgs>(raw);
            if (args == null || string.IsNullOrWhiteSpace(args.componentType) || string.IsNullOrWhiteSpace(args.propertyPath))
                throw new ArgumentException("componentType and propertyPath are required.");
            if (args.propertyPath.Length > 256 || args.propertyPath.StartsWith("m_Script", StringComparison.Ordinal))
                throw new ArgumentException("Inspector property path is not permitted.");
            var go = Selection.activeGameObject ?? throw new InvalidOperationException("Select a GameObject first.");
            var components = go.GetComponents<Component>();
            var matches = new List<Component>();
            foreach (var component in components)
                if (component != null && component.GetType().FullName == args.componentType) matches.Add(component);
            if (matches.Count != 1) throw new InvalidOperationException("Component type must match exactly one component on the selected GameObject.");
            var target = matches[0];
            var serialized = new SerializedObject(target);
            var property = serialized.FindProperty(args.propertyPath);
            if (property == null || !property.editable || property.isArray)
                throw new InvalidOperationException("Property does not exist or is not editable.");
            Undo.RecordObject(target, "CodeAgent Inspector Change");
            switch (property.propertyType)
            {
                case SerializedPropertyType.Integer:
                    if (!long.TryParse(args.value, out var integer)) throw new ArgumentException("Expected an integer value.");
                    property.longValue = integer; break;
                case SerializedPropertyType.Boolean:
                    if (!bool.TryParse(args.value, out var boolean)) throw new ArgumentException("Expected true or false.");
                    property.boolValue = boolean; break;
                case SerializedPropertyType.Float:
                    if (!double.TryParse(args.value, System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out var number))
                        throw new ArgumentException("Expected a numeric value.");
                    property.doubleValue = number; break;
                case SerializedPropertyType.String:
                    property.stringValue = args.value ?? ""; break;
                case SerializedPropertyType.Enum:
                    if (!int.TryParse(args.value, out var enumIndex) || enumIndex < 0 || enumIndex >= property.enumDisplayNames.Length)
                        throw new ArgumentException("Expected a valid enum index.");
                    property.enumValueIndex = enumIndex; break;
                default:
                    throw new InvalidOperationException("This Inspector property type is read-only through the bridge.");
            }
            serialized.ApplyModifiedProperties();
            EditorUtility.SetDirty(target);
            return "{\\"updated\\":true,\\"component\\":\\"" + args.componentType + "\\",\\"property\\":\\"" + args.propertyPath + "\\"}";
        }

        [Serializable] private sealed class SceneOpenArgs { public string path; }
        private static string OpenScene(string raw)
        {
            var args = JsonUtility.FromJson<SceneOpenArgs>(raw);
            if (args == null || string.IsNullOrWhiteSpace(args.path)) throw new ArgumentException("Scene path is required.");
            var projectRoot = Directory.GetParent(Application.dataPath).FullName;
            var fullPath = Path.GetFullPath(Path.Combine(projectRoot, args.path));
            var assetsRoot = Path.GetFullPath(Application.dataPath) + Path.DirectorySeparatorChar;
            if (!fullPath.StartsWith(assetsRoot, StringComparison.OrdinalIgnoreCase) || !fullPath.EndsWith(".unity", StringComparison.OrdinalIgnoreCase))
                throw new UnauthorizedAccessException("Only .unity scenes inside the project's Assets folder can be opened.");
            if (!File.Exists(fullPath)) throw new FileNotFoundException("Scene not found.", fullPath);
            var scene = EditorSceneManager.OpenScene(fullPath, OpenSceneMode.Single);
            return "{\\"opened\\":true,\\"path\\":\\"" + scene.path + "\\"}";
        }

        private static string SelectionJson()
        {
            var ids = new List<string>();
            foreach (var obj in Selection.objects) ids.Add(GlobalObjectId.GetGlobalObjectIdSlow(obj).ToString());
            return JsonUtility.ToJson(new StringArray { values = ids.ToArray() });
        }
        [Serializable] private sealed class StringArray { public string[] values; }

        private static string SetSelection(string raw)
        {
            var args = JsonUtility.FromJson<SelectionArgs>(raw);
            if (args == null || args.globalIds == null || args.globalIds.Length > 100) throw new ArgumentException("globalIds must contain at most 100 items.");
            var objects = new List<UnityEngine.Object>();
            foreach (var id in args.globalIds)
                if (GlobalObjectId.TryParse(id, out var parsed)) {
                    var obj = GlobalObjectId.GlobalObjectIdentifierToObjectSlow(parsed);
                    if (obj != null) objects.Add(obj);
                }
            Selection.objects = objects.ToArray();
            return "{\"selected\":" + objects.Count + "}";
        }
        private static string CreateGameObject(string raw)
        {
            var args = JsonUtility.FromJson<CreateArgs>(raw) ?? new CreateArgs();
            if (string.IsNullOrWhiteSpace(args.name) || args.name.Length > 128) throw new ArgumentException("Invalid GameObject name.");
            var go = new GameObject(args.name);
            if (!string.IsNullOrEmpty(args.parent)) {
                var parent = GameObject.Find(args.parent);
                if (parent == null) { UnityEngine.Object.DestroyImmediate(go); throw new ArgumentException("Parent GameObject not found."); }
                go.transform.SetParent(parent.transform, false);
            }
            Undo.RegisterCreatedObjectUndo(go, "CodeAgent Create GameObject");
            Selection.activeGameObject = go;
            return "{\"name\":" + JsonUtility.ToJson(new NameValue { value = go.name }).Replace("{\"value\":", "").TrimEnd('}') +
                ",\"instanceId\":" + go.GetInstanceID() + "}";
        }
        private static string DeleteSelection()
        {
            if (Selection.gameObjects.Length == 0) throw new InvalidOperationException("Select one or more GameObjects first.");
            var count = Selection.gameObjects.Length;
            foreach (var go in Selection.gameObjects) Undo.DestroyObjectImmediate(go);
            return "{\"deleted\":" + count + "}";
        }
        [Serializable] private sealed class BuildArgs { public string[] scenes; public string location; public BuildTarget target = BuildTarget.StandaloneWindows64; }
        private static string BuildPlayer(string raw)
        {
            var args = JsonUtility.FromJson<BuildArgs>(raw);
            if (args == null || string.IsNullOrWhiteSpace(args.location)) throw new ArgumentException("Build output location is required.");
            var projectRoot = Directory.GetParent(Application.dataPath).FullName;\n            var outputPath = Path.GetFullPath(Path.Combine(projectRoot, args.location));\n            var rootPrefix = Path.GetFullPath(projectRoot) + Path.DirectorySeparatorChar;\n            if (!outputPath.StartsWith(rootPrefix, StringComparison.OrdinalIgnoreCase)) throw new UnauthorizedAccessException("Build output must stay inside the Unity project folder.");\n            var scenes = args.scenes != null && args.scenes.Length > 0 ? args.scenes : new[] { SceneManager.GetActiveScene().path };
            var report = BuildPipeline.BuildPlayer(new BuildPlayerOptions {
                scenes = scenes, locationPathName = outputPath,
                target = args.target, options = BuildOptions.None
            });
            return "{\"result\":" + (int)report.summary.result + ",\"errors\":" + report.summary.totalErrors +
                ",\"warnings\":" + report.summary.totalWarnings + ",\"output\":" +
                JsonUtility.ToJson(new NameValue { value = report.summary.outputPath }).Replace("{\"value\":", "").TrimEnd('}') + "}";
        }

        private static void RequireApproval(string action)
        {
            // Approval is checked by the authenticated CodeAgent caller before dispatch.
            // The adapter intentionally does not infer consent from model intent.
            if (!SessionState.GetBool("CodeAgent.Approved", false))
                throw new UnauthorizedAccessException(action + " is blocked. Enable the one-shot approval in Tools > CodeAgent > Allow next mutation.");
            SessionState.SetBool("CodeAgent.Approved", false);
        }

        private static bool FixedEquals(string a, string b)
        {
            var x = Encoding.UTF8.GetBytes(a ?? "");
            var y = Encoding.UTF8.GetBytes(b ?? "");
            var diff = x.Length ^ y.Length;
            for (var i = 0; i < Math.Min(x.Length, y.Length); i++) diff |= x[i] ^ y[i];
            return diff == 0;
        }
        private static void Stop()
        {
            try { cancellation?.Cancel(); } catch { }
            try { listener?.Stop(); listener?.Close(); } catch { }
            listener = null;
        }

        [MenuItem("Tools/CodeAgent/Allow next mutation")]
        private static void ApproveNextMutation()
        {
            SessionState.SetBool("CodeAgent.Approved", true);
            Debug.LogWarning("[CodeAgent] One mutation approved. This approval expires after one mutating command or Editor restart.");
        }
        [MenuItem("Tools/CodeAgent/Copy bridge token")]
        private static void CopyToken()
        {
            EditorGUIUtility.systemCopyBuffer = token;
            Debug.Log("[CodeAgent] Bridge token copied to clipboard. Set CODEAGENT_UNITY_TOKEN to this value.");
        }

        [MenuItem("Tools/CodeAgent/Regenerate bridge token")]
        private static void RegenerateToken()
        {
            var bytes = new byte[32];
            using (var rng = RandomNumberGenerator.Create()) rng.GetBytes(bytes);
            token = Convert.ToBase64String(bytes);
            EditorPrefs.SetString(TokenKey, token);
            Debug.LogWarning("[CodeAgent] Bridge token regenerated. Update CODEAGENT_UNITY_TOKEN before reconnecting.");
        }
    }
}
#endif
