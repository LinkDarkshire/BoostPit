pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import CrossPatch.Bridge 1.0

// Check box with a 20 px indicator and body text.
CheckBox {
    id: root

    readonly property real boxSize: 20

    implicitHeight: Math.max(Theme.metrics.controlH, label.implicitHeight)
    implicitWidth: root.boxSize + Theme.metrics.spaceS + label.implicitWidth
    spacing: Theme.metrics.spaceS
    padding: 0
    hoverEnabled: true

    Accessible.role: Accessible.CheckBox
    Accessible.name: root.text

    indicator: Rectangle {
        x: 0
        y: (root.height - height) / 2
        width: root.boxSize
        height: root.boxSize
        radius: Theme.metrics.radiusS
        color: !root.enabled ? Theme.colors.bgCard : (root.checked ? Theme.colors.blue600 : Theme.colors.bgInput)
        border.width: Theme.metrics.borderPx
        border.color: !root.enabled ? Theme.colors.borderSubtle : (root.hovered ? Theme.colors.cyan400 : (root.checked ? Theme.colors.blue400 : Theme.colors.borderStrong))

        CpIcon {
            anchors.centerIn: parent
            visible: root.checkState !== Qt.Unchecked
            name: root.checkState === Qt.PartiallyChecked ? "more" : "check"
            size: 16
            tone: root.enabled ? "normal" : "disabled"
        }

        Rectangle {
            visible: root.visualFocus
            anchors.fill: parent
            anchors.margins: -(Theme.metrics.focusPx + 2)
            radius: Theme.metrics.radiusS + Theme.metrics.focusPx + 2
            color: Qt.alpha(Theme.colors.bgBase, 0)
            border.width: Theme.metrics.focusPx
            border.color: Theme.colors.cyan400
        }
    }

    contentItem: CpText {
        id: label

        leftPadding: root.boxSize + root.spacing
        text: root.text
        color: root.enabled ? Theme.colors.textPrimary : Theme.colors.textDisabled
        verticalAlignment: Text.AlignVCenter
        wrapMode: Text.Wrap
    }
}
