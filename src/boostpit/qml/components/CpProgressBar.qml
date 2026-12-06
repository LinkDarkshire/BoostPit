pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import BoostPit.Bridge 1.0

// Progress bar, 8 px high (DESIGN 6.1). Indeterminate mode moves a block; it stands still with
// reduced motion.
ProgressBar {
    id: root

    implicitHeight: 8
    implicitWidth: Theme.metrics.cardMinW

    Accessible.role: Accessible.ProgressBar

    background: Rectangle {
        radius: height / 2
        color: Theme.colors.bgInput
        border.width: Theme.metrics.borderPx
        border.color: Theme.colors.borderSubtle
    }

    contentItem: Item {
        clip: true

        Rectangle {
            id: fill

            objectName: "progressFill"
            height: parent.height
            radius: height / 2
            color: Theme.colors.blue500
            width: root.indeterminate ? parent.width * 0.3 : parent.width * root.visualPosition

            NumberAnimation on x {
                // qmllint disable missing-property
                running: root.indeterminate && !Theme.reducedMotion && root.visible && Qt.application.state === Qt.ApplicationActive
                // qmllint enable missing-property
                from: -fill.width
                to: fill.parent.width
                duration: Theme.metrics.slowMs * 4
                loops: Animation.Infinite
            }
        }
    }
}
