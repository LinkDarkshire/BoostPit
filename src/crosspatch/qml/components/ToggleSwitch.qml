pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import CrossPatch.Bridge 1.0

// ON/OFF switch (DESIGN 6.6): track 60 x 28 that grows with longer translations, 4 px
// invisible hit margin on each side. The caller sets Accessible.name to the mod name.
Switch {
    id: root

    // Forces a visual state for galleries and tests: "", "hover" or "focus".
    property string forceState: ""
    readonly property bool isFocus: root.forceState === "focus" || root.visualFocus
    readonly property bool isHover: root.enabled && (root.forceState === "hover" || root.hovered)
    // Gap between track edge and knob.
    readonly property real knobInset: Theme.metrics.spaceXs - Theme.metrics.borderPx
    readonly property real knobSize: Theme.metrics.toggleH - 2 * root.knobInset
    // Invisible hit margin per side (8 px in total larger than the track).
    readonly property real hitMargin: Theme.metrics.spaceXs
    // Width of the visible track.
    readonly property real trackWidth: Math.max(Theme.metrics.toggleW, root.knobInset + root.knobSize + Theme.metrics.spaceXs + Math.max(onMetrics.advanceWidth, offMetrics.advanceWidth) + Theme.metrics.spaceS)

    implicitWidth: root.trackWidth + 2 * root.hitMargin
    implicitHeight: Theme.metrics.toggleH + 2 * root.hitMargin
    padding: 0
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus
    opacity: root.enabled ? 1 : 0.4

    Accessible.role: Accessible.CheckBox
    Accessible.checkable: true
    Accessible.checked: root.checked

    TextMetrics {
        id: onMetrics

        font.family: Theme.typeStyles.caption.family
        font.pixelSize: Theme.typeStyles.caption.pixelSize
        font.weight: Theme.typeStyles.caption.weight
        font.letterSpacing: Theme.typeStyles.caption.letterSpacing
        text: qsTr("ON")
    }

    TextMetrics {
        id: offMetrics

        font.family: Theme.typeStyles.caption.family
        font.pixelSize: Theme.typeStyles.caption.pixelSize
        font.weight: Theme.typeStyles.caption.weight
        font.letterSpacing: Theme.typeStyles.caption.letterSpacing
        text: qsTr("OFF")
    }

    indicator: Rectangle {
        id: track

        objectName: "toggleTrack"
        x: root.hitMargin
        y: root.hitMargin
        width: root.trackWidth
        height: Theme.metrics.toggleH
        radius: height / 2
        color: root.checked ? Theme.colors.blue600 : Theme.colors.bgInput
        border.width: Theme.metrics.borderPx
        border.color: root.isHover ? Theme.colors.cyan400 : (root.checked ? Theme.colors.blue400 : Theme.colors.borderStrong)

        Behavior on color {
            enabled: !Theme.reducedMotion

            ColorAnimation {
                duration: Theme.metrics.fastMs
            }
        }

        CpText {
            id: stateText

            objectName: "toggleText"
            anchors.verticalCenter: parent.verticalCenter
            x: root.checked ? Theme.metrics.spaceS : parent.width - width - Theme.metrics.spaceS
            text: root.checked ? qsTr("ON") : qsTr("OFF")
            typeStyle: "caption"
            color: root.checked ? Theme.colors.textPrimary : Theme.colors.textSecondary
        }

        Rectangle {
            id: knob

            objectName: "toggleKnob"
            width: root.knobSize
            height: root.knobSize
            radius: root.knobSize / 2
            y: (parent.height - height) / 2
            x: root.checked ? parent.width - width - root.knobInset : root.knobInset
            color: root.checked ? Theme.colors.textPrimary : Theme.colors.textSecondary

            Behavior on x {
                enabled: !Theme.reducedMotion

                NumberAnimation {
                    duration: Theme.metrics.fastMs
                    easing.type: Easing.OutCubic
                }
            }
        }

        Rectangle {
            visible: root.isFocus
            anchors.fill: parent
            anchors.margins: -(Theme.metrics.focusPx + 2)
            radius: height / 2
            color: Qt.alpha(Theme.colors.bgBase, 0)
            border.width: Theme.metrics.focusPx
            border.color: Theme.colors.cyan400
        }
    }

    background: Item {}
    contentItem: Item {}
}
