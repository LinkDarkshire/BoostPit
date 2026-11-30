pragma ComponentBehavior: Bound
import QtQuick
import CrossPatch.Bridge 1.0
import "../components"

// Status line at the bottom (24 px); hidden in the compact profile where the BottomBar
// shows the status.
Rectangle {
    id: root

    implicitHeight: Theme.metrics.statusH
    color: Theme.colors.bgBase

    Accessible.role: Accessible.StatusBar
    Accessible.name: App.statusText

    CpText {
        objectName: "statusText"
        x: Theme.metrics.spaceL
        width: parent.width - 2 * Theme.metrics.spaceL
        anchors.verticalCenter: parent.verticalCenter
        text: App.statusText
        typeStyle: "small"
        color: Theme.colors.textSecondary
        elide: Text.ElideRight
    }
}
