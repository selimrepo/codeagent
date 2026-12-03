# Unity Editor Bridge

Install this directory as a local Unity Package: in `Packages/manifest.json`, add `"com.codeagent.ide-bridge": "file:../path/to/codeagent/integrations/unity"`. Requires Unity 2021.3 LTS or newer; the package declares the Unity Test Framework dependency.

After the Editor domain reload, the bridge listens only on `127.0.0.1:47831`. In Unity use **Tools → CodeAgent → Copy bridge token**, then set `CODEAGENT_UNITY_TOKEN` in the environment of the CodeAgent process. Restart CodeAgent after changing the variable. The token is stored in EditorPrefs; use **Regenerate bridge token** to rotate it.

## Commands
- Read-only: `unity.status`, `unity.hierarchy.list`, `unity.selection.get`, `unity.inspector.get`
- Mutating: `unity.selection.set`, `unity.inspector.set`, `unity.scene.open`, `unity.gameobject.create`, `unity.gameobject.delete`, `unity.scene.save`, `unity.playmode.set`, `unity.tests.run`, `unity.build.player`

Mutating commands require one-shot human approval in the Editor: **Tools → CodeAgent → Allow next mutation**. This approval is consumed by the next mutating operation. Deleting removes selected GameObjects and uses Unity Undo. Inspector writes are limited to integer, boolean, float, string and enum properties; unsupported serialized property types remain read-only. Scene-open paths are restricted to `.unity` files under the project Assets directory. Build output paths must remain inside the project folder. Test execution is asynchronous in Unity's Test Runner; this adapter reports that a run was started, not a final pass/fail verdict. Build returns the BuildReport summary.

The bridge processes Unity APIs on the Editor main thread. HTTP requests time out after 45 seconds; do not issue long-running builds through a synchronous request. Arbitrary reflection, arbitrary asset writes, and shell execution are not exposed.
