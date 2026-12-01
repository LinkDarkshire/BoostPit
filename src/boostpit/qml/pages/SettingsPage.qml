pragma ComponentBehavior: Bound
import QtQuick
import "../components"

// Settings page. Placeholder until the settings form is built.
Item {
    EmptyState {
        anchors.fill: parent
        iconName: "settings"
        title: qsTr("Settings")
        text: qsTr("The settings form is not available yet.")
    }
}
