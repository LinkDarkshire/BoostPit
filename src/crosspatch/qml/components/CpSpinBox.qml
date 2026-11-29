pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import CrossPatch.Bridge 1.0

// Numeric input, 36 px high, with ghost buttons for up and down.
SpinBox {
    id: root

    implicitHeight: Theme.metrics.controlH
    implicitWidth: 120
    editable: true
    leftPadding: Theme.metrics.spaceS
    rightPadding: 2 * Theme.metrics.controlH
    hoverEnabled: true

    Accessible.role: Accessible.SpinBox

    contentItem: TextInput {
        text: root.textFromValue(root.value, root.locale)
        font.family: Theme.typeStyles.body.family
        font.pixelSize: Theme.typeStyles.body.pixelSize
        font.weight: Theme.typeStyles.body.weight
        color: root.enabled ? Theme.colors.textPrimary : Theme.colors.textDisabled
        selectionColor: Theme.colors.blue600
        selectedTextColor: Theme.colors.textPrimary
        verticalAlignment: Qt.AlignVCenter
        readOnly: !root.editable
        validator: root.validator
        inputMethodHints: Qt.ImhFormattedNumbersOnly
    }

    up.indicator: Item {
        x: root.width - width
        height: root.height
        width: Theme.metrics.controlH

        CpIcon {
            anchors.centerIn: parent
            name: "chevron-down"
            rotation: 180
            size: 16
            tone: !root.up.indicator.enabled ? "disabled" : (root.up.pressed ? "active" : "secondary")
        }
    }

    down.indicator: Item {
        x: root.width - 2 * width
        height: root.height
        width: Theme.metrics.controlH

        CpIcon {
            anchors.centerIn: parent
            name: "chevron-down"
            size: 16
            tone: !root.down.indicator.enabled ? "disabled" : (root.down.pressed ? "active" : "secondary")
        }
    }

    background: Rectangle {
        radius: Theme.metrics.radiusS
        color: Theme.colors.bgInput
        border.width: root.activeFocus ? Theme.metrics.focusPx : Theme.metrics.borderPx
        border.color: !root.enabled ? Theme.colors.borderSubtle : (root.activeFocus || root.hovered ? Theme.colors.cyan400 : Theme.colors.borderStrong)
    }
}
