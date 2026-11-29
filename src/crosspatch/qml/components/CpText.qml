pragma ComponentBehavior: Bound
import QtQuick
import CrossPatch.Bridge 1.0

// Text that applies one of the named type styles of the design system (DESIGN 3).
Text {
    id: root

    // Name of the style in Theme.typeStyles (display, h1, h2, cardTitle, button, body, ...).
    property string typeStyle: "body"

    color: Theme.colors.textPrimary
    font.family: Theme.typeStyles[root.typeStyle].family
    font.pixelSize: Theme.typeStyles[root.typeStyle].pixelSize
    font.weight: Theme.typeStyles[root.typeStyle].weight
    font.italic: Theme.typeStyles[root.typeStyle].italic
    font.letterSpacing: Theme.typeStyles[root.typeStyle].letterSpacing
    font.capitalization: Theme.typeStyles[root.typeStyle].uppercase ? Font.AllUppercase : Font.MixedCase
}
