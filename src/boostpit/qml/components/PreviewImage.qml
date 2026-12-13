pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Shapes
import BoostPit.Bridge 1.0

// Preview image 16:9 with placeholder (DESIGN 9.4, 9.5). The placeholder (diagonal gradient,
// seeded speed lines, category icon) shows while the image loads or is missing.
Item {
    id: root

    // Image URL image://preview/... ; empty or any other scheme shows the placeholder.
    property url source
    // Seed for the placeholder speed lines (folder name or item id).
    property string seed: ""
    // Category icon for the placeholder.
    property string iconName: "cat-other"
    // True once the image is displayed.
    readonly property bool loaded: image.status === Image.Ready
    readonly property alias status: image.status
    // Source URL that was handed to the Previews store (for release on change/destruction).
    property string requested: ""
    // True while the delegate sits in the reuse pool: no image is held or requested.
    property bool isPooled: false

    // Asks the Previews store for the image; image://preview URLs resolve when the store has
    // the decoded image (ready signal), other URLs are used as they are.
    function refresh(): void {
        if (root.isPooled)
            return;
        // Only image://preview/ sources are loaded; file:, http(s): and everything else
        // would bypass the provider checks and shows the placeholder instead.
        const raw = root.source.toString();
        const src = raw.startsWith("image://preview/") ? raw : "";
        if (src === root.requested)
            return;
        if (root.requested !== "")
            Previews.release(root.requested);
        root.requested = src;
        image.source = src === "" ? "" : Previews.request(src, Math.round(root.width * Screen.devicePixelRatio), Math.round(root.height * Screen.devicePixelRatio));
    }

    // The delegate was put into the reuse pool (GridView/ListView.onPooled): give the image back
    // to the store (cancels a running job) and drop the texture reference.
    function pool(): void {
        if (root.requested !== "")
            Previews.release(root.requested);
        root.requested = "";
        image.source = "";
        root.isPooled = true;
    }

    // The delegate leaves the pool (onReused) with its new data: request the image again.
    function reuse(): void {
        root.isPooled = false;
        root.refresh();
    }

    onSourceChanged: root.refresh()
    Component.onCompleted: root.refresh()
    Component.onDestruction: {
        if (root.requested !== "")
            Previews.release(root.requested);
    }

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

    Connections {
        target: Previews

        function onReady(source: string, url: string): void {
            if (source === root.requested)
                image.source = url;
        }
    }

    // The image is served synchronously from the Previews cache (GUI thread only, T-101):
    // never set asynchronous: true here, that would run Python in Qt's pixmap loader thread.
    Image {
        id: image

        anchors.fill: parent
        sourceSize: Qt.size(root.width * Screen.devicePixelRatio, root.height * Screen.devicePixelRatio)
        fillMode: Image.PreserveAspectCrop
        asynchronous: false
        cache: true
        visible: root.loaded
    }
}
