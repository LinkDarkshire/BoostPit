pragma ComponentBehavior: Bound
import QtQuick
import CrossPatch.Bridge 1.0
import "../components"

// Installed mods page. Placeholder until T-051 delivers the card grid.
Item {
    EmptyState {
        anchors.fill: parent
        iconName: "folder-open"
        title: qsTr("No mods installed yet")
        text: qsTr("Mods you install appear here. Browse GameBanana to find some.")
        actionText: qsTr("Browse mods")
        onActionTriggered: App.setCurrentTab(1)
    }
}
