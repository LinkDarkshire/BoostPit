pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import CrossPatch.Bridge 1.0

// Standard button with the variants of DESIGN 6.7 (secondary, primary, accentOutline,
// danger, ghost). Icon-only buttons are 36 x 36 and need an Accessible.name from the caller.
Button {
    id: root

    property string variant: "secondary"
    // Optional icon name (20 px) in front of the text.
    property string iconName: ""
    // Forces a visual state for galleries and tests: "", "hover", "pressed" or "focus".
    property string forceState: ""

    readonly property bool isHover: root.enabled && (root.forceState === "hover" || root.hovered)
    readonly property bool isDown: root.enabled && (root.forceState === "pressed" || root.down)
    readonly property bool isFocus: root.forceState === "focus" || root.visualFocus
    readonly property bool iconOnly: root.text === "" && root.iconName !== ""
    readonly property color fillColor: root.resolveFill()
    readonly property color borderColor: root.resolveBorder()
    readonly property color textColor: root.resolveText()
    readonly property bool hasBorder: !root.enabled || root.variant === "secondary" || root.variant === "primary" || root.variant === "accentOutline" || (root.variant === "danger" && root.isHover)

    function none(): color {
        return Qt.alpha(Theme.colors.bgBase, 0);
    }

    function resolveFill(): color {
        if (!root.enabled)
            return Theme.colors.bgCard;
        if (root.isDown)
            return Theme.colors.bgSelected;
        switch (root.variant) {
        case "primary":
            return Theme.colors.blue600;
        case "danger":
            return Theme.colors.danger600;
        case "accentOutline":
            return root.isHover ? Theme.colors.bgCardHover : root.none();
        case "ghost":
            return root.isHover ? Theme.colors.bgCardHover : root.none();
        default:
            return root.isHover ? Theme.colors.bgCardHover : Theme.colors.bgCard;
        }
    }

    function resolveBorder(): color {
        if (!root.enabled)
            return Theme.colors.borderSubtle;
        switch (root.variant) {
        case "primary":
            return root.isHover ? Theme.colors.cyan400 : Theme.colors.blue400;
        case "danger":
            return root.isHover ? Theme.colors.danger400 : root.none();
        case "accentOutline":
            return Theme.colors.gold400;
        case "ghost":
            return root.none();
        default:
            return root.isHover ? Theme.colors.cyan400 : Theme.colors.borderStrong;
        }
    }

    function resolveText(): color {
        if (!root.enabled)
            return Theme.colors.textDisabled;
        switch (root.variant) {
        case "accentOutline":
            return Theme.colors.gold400;
        case "ghost":
            return (root.isHover || root.isDown) ? Theme.colors.textPrimary : Theme.colors.textSecondary;
        default:
            return Theme.colors.textPrimary;
        }
    }

    implicitHeight: Theme.metrics.controlH
    implicitWidth: root.iconOnly ? root.implicitHeight : Math.max(root.implicitHeight, row.implicitWidth + 2 * Theme.metrics.spaceL)
    padding: 0
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus

    Accessible.role: Accessible.Button
    Accessible.name: root.text !== "" ? root.text : root.iconName

    background: Rectangle {
        radius: Theme.metrics.radiusS
        color: root.fillColor
        border.width: root.hasBorder ? Theme.metrics.borderPx : 0
        border.color: root.borderColor

        Behavior on color {
            enabled: !Theme.reducedMotion

            ColorAnimation {
                duration: Theme.metrics.fastMs
            }
        }

        Rectangle {
            visible: root.isFocus
            anchors.fill: parent
            anchors.margins: -(Theme.metrics.focusPx + 2)
            radius: Theme.metrics.radiusS + Theme.metrics.focusPx + 2
            color: Qt.alpha(Theme.colors.bgBase, 0)
            border.width: Theme.metrics.focusPx
            border.color: Theme.colors.cyan400
        }
    }

    contentItem: Item {
        implicitWidth: row.implicitWidth
        implicitHeight: row.implicitHeight

        Row {
            id: row

            anchors.centerIn: parent
            spacing: Theme.metrics.spaceS

            CpIcon {
                visible: root.iconName !== ""
                anchors.verticalCenter: parent.verticalCenter
                name: root.iconName
                size: 20
                color: root.textColor
            }

            CpText {
                visible: root.text !== ""
                anchors.verticalCenter: parent.verticalCenter
                text: root.text
                typeStyle: "button"
                color: root.textColor
            }
        }
    }
}
