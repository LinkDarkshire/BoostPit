pragma ComponentBehavior: Bound
import QtQuick
import BoostPit.Bridge 1.0
import "../components"

// One setting: title and explanation on the left, the control (slot) on the right. The text
// column wraps; the control keeps its own width.
Item {
    id: root

    property string title: ""
    property string description: ""
    default property alias control: controlArea.data

    implicitHeight: Math.max(texts.implicitHeight, controlArea.height)

    Column {
        id: texts

        anchors.left: parent.left
        anchors.right: controlArea.left
        anchors.rightMargin: Theme.metrics.spaceL
        anchors.verticalCenter: parent.verticalCenter
        spacing: Theme.metrics.spaceXs

        CpText {
            objectName: "rowTitle"
            width: parent.width
            text: root.title
            wrapMode: Text.Wrap
        }

        CpText {
            objectName: "rowDescription"
            visible: root.description !== ""
            width: parent.width
            text: root.description
            typeStyle: "small"
            color: Theme.colors.textSecondary
            wrapMode: Text.Wrap
        }
    }

    Item {
        id: controlArea

        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        width: childrenRect.width
        height: childrenRect.height
    }
}
