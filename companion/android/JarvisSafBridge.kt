package com.jarvis.companion.saf

import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.core.content.FileProvider
import java.io.File

/**
 * JARVIS Android Companion — Storage Access Framework (SAF) & Share Sheet Bridge.
 *
 * Strictly uses official Android user-consent pickers so JARVIS only touches
 * files and folders explicitly selected by the user.
 */
object JarvisSafBridge {

    fun buildOpenFolderIntent(): Intent {
        return Intent(Intent.ACTION_OPEN_DOCUMENT_TREE).apply {
            addFlags(
                Intent.FLAG_GRANT_READ_URI_PERMISSION or
                    Intent.FLAG_GRANT_WRITE_URI_PERMISSION or
                    Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION
            )
        }
    }

    fun buildCreateDocumentIntent(filename: String, mimeType: String): Intent {
        return Intent(Intent.ACTION_CREATE_DOCUMENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE)
            type = mimeType
            putExtra(Intent.EXTRA_TITLE, filename)
        }
    }

    fun persistFolderPermission(context: Context, treeUri: Uri) {
        val flags = Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION
        context.contentResolver.takePersistableUriPermission(treeUri, flags)
    }

    fun writeBytesToDocument(context: Context, documentUri: Uri, data: ByteArray): Boolean {
        context.contentResolver.openOutputStream(documentUri, "wt")?.use { out ->
            out.write(data)
            out.flush()
            return true
        }
        return false
    }

    fun buildShareSheetIntent(
        context: Context,
        authority: String,
        file: File,
        mimeType: String,
        chooserTitle: String = "Share via JARVIS"
    ): Intent {
        val contentUri = FileProvider.getUriForFile(context, authority, file)
        val sendIntent = Intent(Intent.ACTION_SEND).apply {
            type = mimeType
            putExtra(Intent.EXTRA_STREAM, contentUri)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        return Intent.createChooser(sendIntent, chooserTitle)
    }
}
