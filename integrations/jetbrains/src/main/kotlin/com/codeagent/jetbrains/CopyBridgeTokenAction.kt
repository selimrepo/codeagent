package com.codeagent.jetbrains

import com.intellij.openapi.actionSystem.AnAction
import com.intellij.openapi.actionSystem.AnActionEvent
import com.intellij.openapi.ide.CopyPasteManager
import com.intellij.openapi.ui.Messages
import java.awt.datatransfer.StringSelection

class CopyBridgeTokenAction : AnAction() {
    override fun actionPerformed(event: AnActionEvent) {
        val project = event.project ?: return
        val component = project.getComponent(CodeAgentProjectService::class.java) ?: return
        CopyPasteManager.getInstance().setContents(StringSelection(component.bridgeToken()))
        Messages.showInfoMessage(project, "Bridge token copied. Set CODEAGENT_JETBRAINS_TOKEN to this value.", "CodeAgent Bridge")
    }
}
