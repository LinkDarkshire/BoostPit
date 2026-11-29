pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Shapes
import CrossPatch.Bridge 1.0

// Card frame with "speed cuts" (DESIGN 6.4): the corners top right and bottom left are cut
// diagonally. Two triangles in the surface color hide image and background in the cut
// corners, the outline follows the same path. Needs no shader or offscreen layer, so it also
// renders correctly with the software renderer. Place it above the card content.
Shape {
    id: root

    // Cut size in px.
    property real cut: Theme.metrics.cardCutPx
    // Radius of the two uncut corners.
    property real cornerRadius: Theme.metrics.radiusS
    // Color of the surface behind the card (fills the cut triangles).
    property color surfaceColor: Theme.colors.bgSurface
    property color borderColor: Theme.colors.borderSubtle
    property real borderWidth: Theme.metrics.borderPx
    // Draws the focus ring (cyan400, 2 px, 2 px gap) around the cut outline.
    property bool focusRing: false

    preferredRendererType: Shape.GeometryRenderer

    // Top-right cut triangle (extended by 1 px beyond the card to cover anti-aliasing).
    ShapePath {
        fillColor: root.surfaceColor
        strokeColor: Qt.alpha(root.surfaceColor, 0)
        strokeWidth: -1

        PathPolyline {
            path: [Qt.point(root.width - root.cut - 1, -1), Qt.point(root.width + 1, -1), Qt.point(root.width + 1, root.cut + 1), Qt.point(root.width - root.cut - 1, -1)]
        }
    }

    // Bottom-left cut triangle.
    ShapePath {
        fillColor: root.surfaceColor
        strokeColor: Qt.alpha(root.surfaceColor, 0)
        strokeWidth: -1

        PathPolyline {
            path: [Qt.point(-1, root.height - root.cut - 1), Qt.point(root.cut + 1, root.height + 1), Qt.point(-1, root.height + 1), Qt.point(-1, root.height - root.cut - 1)]
        }
    }

    ShapePath {
        id: border

        readonly property real o: -root.borderWidth / 2
        readonly property real k: border.o * (Math.SQRT2 - 1)
        readonly property real rr: Math.max(0, root.cornerRadius + border.o)

        fillColor: Qt.alpha(root.surfaceColor, 0)
        strokeColor: root.borderColor
        strokeWidth: root.borderWidth > 0 ? root.borderWidth : -1
        joinStyle: ShapePath.MiterJoin
        startX: -border.o
        startY: root.cornerRadius

        PathArc {
            x: root.cornerRadius
            y: -border.o
            radiusX: border.rr
            radiusY: border.rr
            direction: PathArc.Clockwise
        }
        PathLine {
            x: root.width - root.cut + border.k
            y: -border.o
        }
        PathLine {
            x: root.width + border.o
            y: root.cut - border.k
        }
        PathLine {
            x: root.width + border.o
            y: root.height - root.cornerRadius
        }
        PathArc {
            x: root.width - root.cornerRadius
            y: root.height + border.o
            radiusX: border.rr
            radiusY: border.rr
            direction: PathArc.Clockwise
        }
        PathLine {
            x: root.cut - border.k
            y: root.height + border.o
        }
        PathLine {
            x: -border.o
            y: root.height - root.cut + border.k
        }
        PathLine {
            x: -border.o
            y: root.cornerRadius
        }
    }

    ShapePath {
        id: ring

        readonly property real o: Theme.metrics.focusPx / 2 + 2
        readonly property real k: ring.o * (Math.SQRT2 - 1)
        readonly property real rr: root.cornerRadius + ring.o

        fillColor: Qt.alpha(root.surfaceColor, 0)
        strokeColor: root.focusRing ? Theme.colors.cyan400 : Qt.alpha(root.surfaceColor, 0)
        strokeWidth: root.focusRing ? Theme.metrics.focusPx : -1
        joinStyle: ShapePath.MiterJoin
        startX: -ring.o
        startY: root.cornerRadius

        PathArc {
            x: root.cornerRadius
            y: -ring.o
            radiusX: ring.rr
            radiusY: ring.rr
            direction: PathArc.Clockwise
        }
        PathLine {
            x: root.width - root.cut + ring.k
            y: -ring.o
        }
        PathLine {
            x: root.width + ring.o
            y: root.cut - ring.k
        }
        PathLine {
            x: root.width + ring.o
            y: root.height - root.cornerRadius
        }
        PathArc {
            x: root.width - root.cornerRadius
            y: root.height + ring.o
            radiusX: ring.rr
            radiusY: ring.rr
            direction: PathArc.Clockwise
        }
        PathLine {
            x: root.cut - ring.k
            y: root.height + ring.o
        }
        PathLine {
            x: -ring.o
            y: root.height - root.cut + ring.k
        }
        PathLine {
            x: -ring.o
            y: root.cornerRadius
        }
    }
}
