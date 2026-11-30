pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import CrossPatch.Bridge 1.0
import "../components"

// One tab of the SpeedTabBar: slanted parallelogram (DESIGN 6.2). The gliding underline is
// drawn by the bar.
AbstractButton {
    id: root

    property bool active: false
    readonly property real skew: Theme.metrics.tabH * Math.tan(Theme.metrics.slantDeg * Math.PI / 180)

    implicitHeight: Theme.metrics.tabH
    implicitWidth: Math.max(Theme.metrics.tabMinW, label.implicitWidth + 2 * root.skew + 2 * Theme.metrics.spaceM)
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus
    padding: 0

    Accessible.role: Accessible.PageTab
    Accessible.name: root.text
    Accessible.checkable: true
    Accessible.checked: root.active

    background: Item {
        SlantShape {
            anchors.fill: parent
            skew: root.skew
            fillColor: root.active ? Theme.colors.bgCard : (root.hovered ? Theme.colors.bgCardHover : Qt.alpha(Theme.colors.bgBase, 0))
        }

        SlantShape {
            visible: root.visualFocus
            anchors.fill: parent
            skew: root.skew
            strokeColor: Theme.colors.cyan400
            strokeWidth: Theme.metrics.focusPx
        }
    }

    contentItem: CpText {
        id: label

        text: root.text
        typeStyle: "h2"
        font.capitalization: Font.AllUppercase
        color: root.active ? Theme.colors.textPrimary : Theme.colors.textSecondary
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
    }
}
