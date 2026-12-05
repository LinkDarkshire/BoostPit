pragma ComponentBehavior: Bound
import QtQuick
import BoostPit.Bridge 1.0
import "../components"

// Context menu of one installed mod (DESIGN 6.4): all former actions of the tree view. One
// instance serves the whole page; openFor() fills it from the card or row that asked.
CpMenu {
    id: root

    // Folder name of the mod the menu acts on.
    property string folder: ""
    property bool valid: true
    property bool hasConfig: false
    property bool canUpdate: false
    property string modType: "pak"

    // Reads the state of a card or row delegate and opens the menu below the pointer.
    function openFor(item: var): void {
        root.folder = item.folderName;
        root.valid = item.valid;
        root.hasConfig = item.hasConfig;
        root.canUpdate = item.badgeList.indexOf("UPDATE") >= 0;
        root.modType = item.modType;
        root.popup();
    }

    objectName: "installedMenu"

    CpMenuItem {
        objectName: "menuEdit"
        text: qsTr("Edit mod info")
        iconName: "edit"
        onTriggered: Installed.editMod(root.folder)
    }

    CpMenuItem {
        objectName: "menuConfigure"
        visible: root.hasConfig
        height: root.hasConfig ? implicitHeight : 0
        text: qsTr("Configure mod...")
        iconName: "settings"
        onTriggered: Installed.configureMod(root.folder)
    }

    CpMenuItem {
        objectName: "menuOpenFolder"
        text: qsTr("Open containing folder")
        iconName: "folder-open"
        onTriggered: Installed.openFolder(root.folder)
    }

    CpMenuItem {
        objectName: "menuCheckUpdates"
        text: qsTr("Check for updates")
        iconName: "refresh"
        onTriggered: Installed.checkUpdates()
    }

    CpMenuItem {
        objectName: "menuUpdate"
        visible: root.canUpdate
        height: root.canUpdate ? implicitHeight : 0
        text: qsTr("Update mod")
        iconName: "update"
        onTriggered: Installed.updateMod(root.folder)
    }

    CpMenuItem {
        objectName: "menuPakContents"
        visible: root.valid && root.modType === "pak"
        height: visible ? implicitHeight : 0
        text: qsTr("View pak contents...")
        iconName: "type-pak"
        onTriggered: Installed.showPakContents(root.folder)
    }

    CpMenuItem {
        objectName: "menuDelete"
        text: qsTr("Delete mod")
        iconName: "delete"
        destructive: true
        onTriggered: Installed.deleteMod(root.folder)
    }
}
