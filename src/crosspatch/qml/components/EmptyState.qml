pragma ComponentBehavior: Bound
import QtQuick
import CrossPatch.Bridge 1.0

// Empty, offline or error state (DESIGN 6.9): centered icon, title, text and an optional action.
Item {
    id: root

    property string iconName: "info"
    property string title: ""
    property string text: ""
    // Label of the optional button; empty hides it.
    property string actionText: ""

    signal actionTriggered

    implicitWidth: column.implicitWidth
    implicitHeight: column.implicitHeight

    Accessible.role: Accessible.StaticText
    Accessible.name: root.title
    Accessible.description: root.text

    Column {
        id: column

        anchors.centerIn: parent
        width: Math.min(root.width, Theme.metrics.cardMaxW * 1.5)
        spacing: Theme.metrics.spaceM

        CpIcon {
            anchors.horizontalCenter: parent.horizontalCenter
            name: root.iconName
            size: 48
            color: Theme.colors.blue400
        }

        CpText {
            width: parent.width
            text: root.title
            typeStyle: "h2"
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.Wrap
        }

        CpText {
            visible: root.text !== ""
            width: parent.width
            text: root.text
            color: Theme.colors.textSecondary
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.Wrap
        }

        CpButton {
            objectName: "emptyAction"
            visible: root.actionText !== ""
            anchors.horizontalCenter: parent.horizontalCenter
            text: root.actionText
            variant: "primary"
            onClicked: root.actionTriggered()
        }
    }
}
