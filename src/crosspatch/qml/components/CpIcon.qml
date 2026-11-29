pragma ComponentBehavior: Bound
import QtQuick
import CrossPatch.Bridge 1.0

// Tinted SVG icon served by the "icon" image provider (DESIGN 8.1).
Item {
    id: root

    // Icon name without extension, e.g. "search".
    property string name: ""
    // Edge length in px (16, 20, 24 or 48).
    property int size: 20
    // Color tone: normal, secondary, disabled, active or onGold.
    property string tone: "normal"
    // Resulting color; defaults to the tone color and may be overridden by the caller.
    property color color: root.toneColor(root.tone)
    // Color as RRGGBB for the provider URL.
    readonly property string hexColor: root.toHex(root.color)
    readonly property bool ready: image.status === Image.Ready

    function toneColor(tone: string): color {
        switch (tone) {
        case "disabled":
            return Theme.colors.textDisabled;
        case "active":
            return Theme.colors.cyan400;
        case "onGold":
            return Theme.colors.onGold;
        case "secondary":
            return Theme.colors.textSecondary;
        default:
            return Theme.colors.textPrimary;
        }
    }

    function toHex(c: color): string {
        const part = v => {
            const s = Math.round(v * 255).toString(16);
            return s.length < 2 ? "0" + s : s;
        };
        return (part(c.r) + part(c.g) + part(c.b)).toUpperCase();
    }

    implicitWidth: root.size
    implicitHeight: root.size

    Accessible.role: Accessible.Graphic
    Accessible.ignored: true

    Image {
        id: image

        anchors.fill: parent
        source: root.name !== "" ? "image://icon/" + root.name + "?color=" + root.hexColor : ""
        sourceSize: Qt.size(root.size * Screen.devicePixelRatio, root.size * Screen.devicePixelRatio)
        fillMode: Image.PreserveAspectFit
        smooth: true
        cache: true
    }
}
