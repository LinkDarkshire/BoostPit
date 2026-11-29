pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import CrossPatch.Bridge 1.0

// Tooltip in the design system; the text is always shown as plain text.
ToolTip {
    id: root

    delay: 500
    timeout: 8000
    padding: Theme.metrics.spaceS

    contentItem: CpText {
        text: root.text
        typeStyle: "small"
        wrapMode: Text.Wrap
    }

    background: Rectangle {
        radius: Theme.metrics.radiusS
        color: Theme.colors.bgOverlay
        border.width: Theme.metrics.borderPx
        border.color: Theme.colors.borderSubtle
    }
}
