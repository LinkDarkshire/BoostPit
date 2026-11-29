pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import CrossPatch.Bridge 1.0

// Category chip as a slanted parallelogram, 32 px high (DESIGN 6.3). "checked" marks the active
// chip; the owner (ChipBar) keeps exactly one chip checked.
AbstractButton {
    id: root

    // Optional category icon name (16 px).
    property string iconName: ""
    // Optional counter; negative hides it.
    property int count: -1
    // Forces a visual state for galleries and tests: "", "hover" or "focus".
    property string forceState: ""

    readonly property bool isHover: root.enabled && (root.forceState === "hover" || root.hovered)
    readonly property bool isFocus: root.forceState === "focus" || root.visualFocus
    readonly property color textColor: !root.enabled ? Theme.colors.textDisabled : (root.checked ? Theme.colors.onGold : Theme.colors.textSecondary)
    // Invisible hit margin per side (DESIGN 10); the visible chip is 32 px high.
    readonly property real hitMargin: Theme.metrics.spaceXs
    readonly property real skew: Theme.metrics.chipH * Math.tan(Theme.metrics.slantDeg * Math.PI / 180)

    implicitHeight: Theme.metrics.chipH + 2 * root.hitMargin
    implicitWidth: row.implicitWidth + 2 * root.skew + Theme.metrics.spaceS + 2 * root.hitMargin
    padding: 0
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus

    Accessible.role: Accessible.RadioButton
    Accessible.name: root.text
    Accessible.checkable: true
    Accessible.checked: root.checked

    background: Item {
        SlantShape {
            objectName: "chipShape"
            anchors.fill: parent
            anchors.margins: root.hitMargin
            skew: root.skew
            fillColor: root.checked && root.enabled ? Theme.colors.gold400 : Theme.colors.bgCard
            strokeColor: !root.enabled ? Theme.colors.borderSubtle : (root.checked ? Theme.colors.gold400 : (root.isHover ? Theme.colors.cyan400 : Theme.colors.borderStrong))
            strokeWidth: Theme.metrics.borderPx
        }

        SlantShape {
            visible: root.isFocus
            anchors.fill: parent
            anchors.margins: root.hitMargin
            skew: root.skew
            strokeColor: Theme.colors.cyan400
            strokeWidth: Theme.metrics.focusPx
            outset: Theme.metrics.focusPx + 2
        }
    }

    contentItem: Item {
        implicitWidth: row.implicitWidth
        implicitHeight: row.implicitHeight

        Row {
            id: row

            anchors.centerIn: parent
            spacing: Theme.metrics.spaceXs + 2

            CpIcon {
                visible: root.iconName !== ""
                anchors.verticalCenter: parent.verticalCenter
                name: root.iconName
                size: 16
                color: root.textColor
            }

            CpText {
                anchors.verticalCenter: parent.verticalCenter
                text: root.text
                typeStyle: "button"
                color: root.textColor
            }

            CpText {
                visible: root.count >= 0
                anchors.verticalCenter: parent.verticalCenter
                text: root.count
                typeStyle: "small"
                color: root.checked && root.enabled ? Theme.colors.onGold : (root.enabled ? Theme.colors.textMuted : Theme.colors.textDisabled)
            }
        }
    }
}
