pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import CrossPatch.Bridge 1.0

// Thin scroll bar (10 px, DESIGN 6.1). Visible only while the content is larger than the view.
ScrollBar {
    id: root

    implicitWidth: root.vertical ? 10 : 0
    implicitHeight: root.vertical ? 0 : 10
    minimumSize: 0.1
    policy: ScrollBar.AsNeeded

    contentItem: Rectangle {
        implicitWidth: 10
        implicitHeight: 10
        radius: Math.min(width, height) / 2
        color: root.pressed ? Theme.colors.cyan400 : (root.hovered ? Theme.colors.blue400 : Theme.colors.borderStrong)
        opacity: root.size < 1 ? 1 : 0
    }

    background: Item {}
}
