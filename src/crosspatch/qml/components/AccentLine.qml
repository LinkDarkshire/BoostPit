pragma ComponentBehavior: Bound
import QtQuick
import CrossPatch.Bridge 1.0

// 3 px accent line with the gradient blue -> cyan -> gold (DESIGN 4).
Rectangle {
    implicitHeight: Theme.metrics.accentLinePx
    implicitWidth: Theme.metrics.dialogMaxW

    gradient: Gradient {
        orientation: Gradient.Horizontal

        GradientStop {
            position: 0
            color: Theme.colors.blue500
        }
        GradientStop {
            position: 0.5
            color: Theme.colors.cyan400
        }
        GradientStop {
            position: 1
            color: Theme.colors.gold400
        }
    }
}
