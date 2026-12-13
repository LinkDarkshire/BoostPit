pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Dialogs

// Native folder chooser used by GameFolderDialog. Kept in its own file so that the
// QtQuick.Dialogs module is only loaded when the user opens the chooser (start path, 16.9).
FolderDialog {
    id: picker

    // Emitted with the chosen folder as a URL string.
    signal chosen(string url)

    objectName: "folderPicker"
    onAccepted: picker.chosen(picker.selectedFolder.toString())
}
