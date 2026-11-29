pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import CrossPatch.Bridge 1.0

// Context or overflow menu (DESIGN 6.1): bgOverlay, radius 8, 1 px border. Fill it with CpMenuItem.
Menu {
    id: root

    implicitWidth: Math.max(Theme.metrics.cardMinW, implicitContentWidth + leftPadding + rightPadding)
    padding: Theme.metrics.spaceXs

    background: Rectangle {
        radius: Theme.metrics.radiusM
        color: Theme.colors.bgOverlay
        border.width: Theme.metrics.borderPx
        border.color: Theme.colors.borderSubtle
    }

    enter: Transition {
        NumberAnimation {
            property: "opacity"
            from: 0
            to: 1
            duration: Theme.reducedMotion ? 0 : Theme.metrics.fastMs
        }
    }
}
