pragma ComponentBehavior: Bound
import QtQuick
import CrossPatch.Bridge 1.0

// Slanted status badge, 20 px high (DESIGN 6.4, 6.5). Always carries text (no color-only info).
Item {
    id: root

    // Label, e.g. qsTr("UPDATE"); rendered with the caption style.
    property string text: ""
    // Preset: update, conflict, invalid, unchecked, installed, wip.
    property string kind: "update"
    property color fillColor: root.kindColors(root.kind).fill
    property color textColor: root.kindColors(root.kind).text
    property color borderColor: root.kindColors(root.kind).border

    function kindColors(kind: string): var {
        const none = Qt.alpha(Theme.colors.bgBase, 0);
        switch (kind) {
        case "conflict":
            return {fill: Theme.colors.warning400, text: Theme.colors.onGold, border: none};
        case "invalid":
            return {fill: Theme.colors.danger600, text: Theme.colors.textPrimary, border: none};
        case "unchecked":
            return {fill: Theme.colors.bgCard, text: Theme.colors.warning400, border: Theme.colors.warning400};
        case "installed":
            return {fill: Theme.colors.success400, text: Theme.colors.onGold, border: none};
        case "wip":
            return {fill: Theme.colors.cyan400, text: Theme.colors.onGold, border: none};
        default:
            return {fill: Theme.colors.gold400, text: Theme.colors.onGold, border: none};
        }
    }

    implicitHeight: 20
    implicitWidth: label.implicitWidth + 2 * shape.skew + Theme.metrics.spaceS

    Accessible.role: Accessible.StaticText
    Accessible.name: root.text

    SlantShape {
        id: shape

        anchors.fill: parent
        fillColor: root.fillColor
        strokeColor: root.borderColor
        strokeWidth: root.borderColor.a > 0 ? Theme.metrics.borderPx : 0
    }

    CpText {
        id: label

        anchors.centerIn: parent
        text: root.text
        typeStyle: "caption"
        color: root.textColor
    }
}
