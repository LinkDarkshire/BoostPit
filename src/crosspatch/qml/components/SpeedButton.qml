pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import CrossPatch.Bridge 1.0

// CTA button as a parallelogram (DESIGN 6.7): one main action per area. On hover, speed lines
// in onGold (alpha 0.15) glide through within 300 ms.
Button {
    id: root

    property string iconName: ""
    // Forces a visual state for galleries and tests: "", "hover", "pressed" or "focus".
    property string forceState: ""

    readonly property bool isHover: root.enabled && (root.forceState === "hover" || root.hovered)
    readonly property bool isDown: root.enabled && (root.forceState === "pressed" || root.down)
    readonly property bool isFocus: root.forceState === "focus" || root.visualFocus
    readonly property color fillColor: !root.enabled ? Theme.colors.bgCard : (root.isDown ? Theme.colors.gold600 : Theme.colors.gold400)
    readonly property color textColor: root.enabled ? Theme.colors.onGold : Theme.colors.textDisabled
    readonly property real skew: root.implicitHeight * Math.tan(Theme.metrics.slantDeg * Math.PI / 180)

    implicitHeight: Theme.metrics.ctaH
    implicitWidth: Math.max(180, row.implicitWidth + 2 * root.skew + 2 * Theme.metrics.spaceL)
    padding: 0
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus

    Accessible.role: Accessible.Button
    Accessible.name: root.text

    background: Item {
        SlantShape {
            anchors.fill: parent
            fillColor: root.fillColor
            strokeColor: Theme.colors.borderSubtle
            strokeWidth: root.enabled ? 0 : Theme.metrics.borderPx
        }

        Item {
            id: lineClip

            x: root.skew
            width: parent.width - 2 * root.skew
            height: parent.height
            clip: true
            visible: root.enabled

            SpeedLines {
                width: lineClip.width
                height: lineClip.height
                seed: "cta"
                count: 5
                color: Theme.colors.onGold
                minAlpha: 0.15
                maxAlpha: 0.15
                x: root.isHover ? 0 : -lineClip.width
                opacity: root.isHover ? 1 : 0

                Behavior on x {
                    enabled: !Theme.reducedMotion

                    NumberAnimation {
                        duration: Theme.metrics.slowMs
                        easing.type: Easing.OutCubic
                    }
                }

                Behavior on opacity {
                    enabled: !Theme.reducedMotion

                    NumberAnimation {
                        duration: Theme.metrics.slowMs
                    }
                }
            }
        }

        SlantShape {
            visible: root.isFocus
            anchors.fill: parent
            strokeColor: Theme.colors.cyan400
            strokeWidth: Theme.metrics.focusPx
            outset: Theme.metrics.focusPx + 2
            skew: root.skew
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
                anchors.verticalCenter: parent.verticalCenter
                text: root.text
                typeStyle: "button"
                font.capitalization: Font.AllUppercase
                color: root.textColor
            }
        }
    }
}
