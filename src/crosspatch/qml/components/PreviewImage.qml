pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Shapes
import CrossPatch.Bridge 1.0

// Preview image 16:9 with placeholder (DESIGN 9.4, 9.5). The placeholder (diagonal gradient,
// seeded speed lines, category icon) shows while the image loads or is missing.
Item {
    id: root

    // Image URL, e.g. image://preview/... ; empty shows the placeholder.
    property url source
    // Seed for the placeholder speed lines (folder name or item id).
    property string seed: ""
    // Category icon for the placeholder.
    property string iconName: "cat-other"
    // True once the image is displayed.
    readonly property bool loaded: image.status === Image.Ready
    readonly property alias status: image.status

    implicitWidth: Theme.metrics.cardMinW
    implicitHeight: Math.round(root.width * 9 / 16)
    clip: true

    Accessible.role: Accessible.Graphic
    Accessible.ignored: true

    Item {
        id: placeholder

        objectName: "previewPlaceholder"
        anchors.fill: parent
        visible: !root.loaded

        Rectangle {
            anchors.fill: parent
            color: Theme.colors.bgCard
        }

        Shape {
            anchors.fill: parent
            preferredRendererType: Shape.GeometryRenderer

            ShapePath {
                strokeWidth: -1
                strokeColor: Qt.alpha(Theme.colors.bgBase, 0)
                fillGradient: LinearGradient {
                    x1: 0
                    y1: 0
                    x2: placeholder.width
                    y2: placeholder.height

                    GradientStop {
                        position: 0
                        color: Theme.colors.bgCard
                    }
                    GradientStop {
                        position: 1
                        color: Qt.alpha(Theme.colors.blue600, 0.35)
                    }
                }

                PathPolyline {
                    path: [Qt.point(0, 0), Qt.point(placeholder.width, 0), Qt.point(placeholder.width, placeholder.height), Qt.point(0, placeholder.height), Qt.point(0, 0)]
                }
            }
        }

        SpeedLines {
            anchors.fill: parent
            seed: root.seed
        }

        CpIcon {
            anchors.centerIn: parent
            name: root.iconName
            size: 48
            tone: "secondary"
        }
    }

    Image {
        id: image

        anchors.fill: parent
        source: root.source
        sourceSize: Qt.size(root.width * Screen.devicePixelRatio, root.height * Screen.devicePixelRatio)
        fillMode: Image.PreserveAspectCrop
        asynchronous: true
        cache: true
        visible: root.loaded
    }
}
