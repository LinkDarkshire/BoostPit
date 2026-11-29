pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import CrossPatch.Bridge 1.0

// Multi-line input. Enter inserts a line break, so a CpDialog does not treat it as "OK".
TextArea {
    id: root

    implicitHeight: Theme.metrics.controlH * 3
    implicitWidth: Theme.metrics.cardMinW
    padding: Theme.metrics.spaceM
    wrapMode: TextEdit.Wrap
    textFormat: TextEdit.PlainText
    color: root.enabled ? Theme.colors.textPrimary : Theme.colors.textDisabled
    placeholderTextColor: Theme.colors.textMuted
    selectionColor: Theme.colors.blue600
    selectedTextColor: Theme.colors.textPrimary
    font.family: Theme.typeStyles.body.family
    font.pixelSize: Theme.typeStyles.body.pixelSize
    font.weight: Theme.typeStyles.body.weight
    selectByMouse: true

    // Tab leaves the field (no keyboard trap); a tab character cannot be typed.
    Keys.onTabPressed: event => {
        const next = root.nextItemInFocusChain(true);
        if (next)
            next.forceActiveFocus(Qt.TabFocusReason);
        event.accepted = true;
    }
    Keys.onBacktabPressed: event => {
        const prev = root.nextItemInFocusChain(false);
        if (prev)
            prev.forceActiveFocus(Qt.BacktabFocusReason);
        event.accepted = true;
    }

    Accessible.role: Accessible.EditableText
    Accessible.name: root.placeholderText

    background: Rectangle {
        radius: Theme.metrics.radiusS
        color: Theme.colors.bgInput
        border.width: root.activeFocus ? Theme.metrics.focusPx : Theme.metrics.borderPx
        border.color: !root.enabled ? Theme.colors.borderSubtle : (root.activeFocus ? Theme.colors.cyan400 : Theme.colors.borderStrong)
    }
}
