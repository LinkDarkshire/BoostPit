pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Shapes
import CrossPatch.Bridge 1.0

// Parallelogram with the 12 degree slant of the design system (tabs, chips, CTA, badges).
// Fills its parent; the stroke lies inside the bounds unless "outset" is used for focus rings.
Shape {
    id: root

    property color fillColor: Qt.alpha(Theme.colors.bgBase, 0)
    property color strokeColor: Qt.alpha(Theme.colors.bgBase, 0)
    property real strokeWidth: 0
    // Horizontal offset of the slanted sides: height * tan(slant).
    property real skew: root.height * Math.tan(Theme.metrics.slantDeg * Math.PI / 180)
    // Outward offset of the outer stroke edge in px (focus ring: 4).
    property real outset: 0
    // Closed polygon; the last point equals the first (no PathPolygon in PySide6 6.12).
    readonly property var points: root.buildPoints(root.width, root.height, root.skew, root.outset - root.strokeWidth / 2)

    function buildPoints(w: real, h: real, skew: real, o: real): var {
        const cs = Math.cos(Theme.metrics.slantDeg * Math.PI / 180);
        const xl = y => skew * (1 - y / h) - o / cs;
        const xr = y => w - skew * y / h + o / cs;
        return [Qt.point(xl(-o), -o), Qt.point(xr(-o), -o), Qt.point(xr(h + o), h + o), Qt.point(xl(h + o), h + o), Qt.point(xl(-o), -o)];
    }

    preferredRendererType: Shape.GeometryRenderer

    ShapePath {
        fillColor: root.fillColor
        strokeColor: root.strokeColor
        strokeWidth: root.strokeWidth > 0 ? root.strokeWidth : -1
        joinStyle: ShapePath.MiterJoin

        PathPolyline {
            path: root.points
        }
    }
}
