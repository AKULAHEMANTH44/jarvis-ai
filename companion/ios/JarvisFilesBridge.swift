import Foundation
import UIKit
import UniformTypeIdentifiers

/// JARVIS iOS / iPadOS Companion — Files App & Share Sheet Bridge.
///
/// Strictly respects iOS sandboxing by using UIDocumentPickerViewController and
/// security-scoped URL access approved interactively by the user.
public final class JarvisFilesBridge: NSObject {

    public static func makeFolderPicker(delegate: UIDocumentPickerDelegate) -> UIDocumentPickerViewController {
        let picker = UIDocumentPickerViewController(forOpeningContentTypes: [.folder], asCopy: false)
        picker.delegate = delegate
        picker.allowsMultipleSelection = false
        return picker
    }

    public static func makeDocumentExportPicker(
        fileURLs: [URL],
        delegate: UIDocumentPickerDelegate
    ) -> UIDocumentPickerViewController {
        let picker = UIDocumentPickerViewController(forExporting: fileURLs, asCopy: true)
        picker.delegate = delegate
        return picker
    }

    public static func makeShareSheet(items: [Any]) -> UIActivityViewController {
        return UIActivityViewController(activityItems: items, applicationActivities: nil)
    }

    public static func withSecurityScopedAccess<T>(url: URL, _ body: (URL) throws -> T) rethrows -> T {
        let granted = url.startAccessingSecurityScopedResource()
        defer {
            if granted {
                url.stopAccessingSecurityScopedResource()
            }
        }
        return try body(url)
    }
}
