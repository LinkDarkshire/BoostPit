pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import CrossPatch.Bridge 1.0

// Single-line input, 36 px high (DESIGN 6.1): bgInput, border borderStrong, cyan border on focus.
TextField {
    id: root

    // Extra space on the left/right for overlays such as icons or a clear button.
    property real leadingInset: 0
    property real trailingInset: 0

    implicitHeight: Theme.metrics.controlH
    implicitWidth: Theme.metrics.cardMinW
    leftPadding: Theme.metrics.spaceM + root.leadingInset
    rightPadding: Theme.metrics.spaceM + root.trailingInset
    verticalAlignment: TextInput.AlignVCenter
    color: root.enabled ? Theme.colors.textPrimary : Theme.colors.textDisabled
    placeholderTextColor: Theme.colors.textMuted
    selectionColor: Theme.colors.blue600
    selectedTextColor: Theme.colors.textPrimary
    font.family: Theme.typeStyles.body.family
    font.pixelSize: Theme.typeStyles.body.pixelSize
    font.weight: Theme.typeStyles.body.weight
    selectByMouse: true

    Accessible.role: Accessible.EditableText
    Accessible.name: root.placeholderText

    background: Rectangle {
        radius: Theme.metrics.radiusS
        color: Theme.colors.bgInput
        border.width: root.activeFocus ? Theme.metrics.focusPx : Theme.metrics.borderPx
        border.color: !root.enabled ? Theme.colors.borderSubtle : (root.activeFocus || root.hovered ? Theme.colors.cyan400 : Theme.colors.borderStrong)
    }
}
