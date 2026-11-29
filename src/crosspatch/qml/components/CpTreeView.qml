pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import CrossPatch.Bridge 1.0

// Tree with 36 px rows (DESIGN 6.1) on QtQuick TreeView. Shows the "display" role of the model
// (a QAbstractItemModel); a click selects, the chevron expands or collapses.
TreeView {
    id: root

    // Emitted on double click for the row.
    signal activated(int row)

    clip: true
    boundsBehavior: Flickable.StopAtBounds
    flickableDirection: Flickable.VerticalFlick
    columnWidthProvider: () => root.width
    selectionModel: ItemSelectionModel {}
    activeFocusOnTab: true

    Accessible.role: Accessible.Tree

    ScrollBar.vertical: CpScrollBar {}

    delegate: Item {
        id: node

        required property TreeView treeView
        required property bool isTreeNode
        required property bool expanded
        required property bool hasChildren
        required property int depth
        required property int row
        required property bool current
        required property var display

        implicitWidth: root.width
        implicitHeight: Theme.metrics.rowH

        Rectangle {
            anchors.fill: parent
            radius: Theme.metrics.radiusS
            color: node.current ? Theme.colors.bgSelected : (hover.hovered ? Theme.colors.bgCardHover : Qt.alpha(Theme.colors.bgBase, 0))
        }

        HoverHandler {
            id: hover
        }

        TapHandler {
            onTapped: {
                node.treeView.selectionModel.setCurrentIndex(node.treeView.index(node.row, 0), ItemSelectionModel.NoUpdate);
            }
            onDoubleTapped: root.activated(node.row)
        }

        CpIcon {
            id: chevron

            x: node.depth * Theme.metrics.spaceXl + Theme.metrics.spaceS
            anchors.verticalCenter: parent.verticalCenter
            visible: node.isTreeNode && node.hasChildren
            name: node.expanded ? "chevron-down" : "chevron-right"
            size: 16
            tone: "secondary"

            TapHandler {
                onTapped: node.treeView.toggleExpanded(node.row)
            }
        }

        CpText {
            x: chevron.x + 16 + Theme.metrics.spaceS
            width: parent.width - x - Theme.metrics.spaceS
            anchors.verticalCenter: parent.verticalCenter
            text: node.display
            elide: Text.ElideRight
        }
    }
}
