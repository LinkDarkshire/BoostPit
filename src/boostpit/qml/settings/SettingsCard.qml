pragma ComponentBehavior: Bound
import QtQuick
import BoostPit.Bridge 1.0
import "../components"

// Section card of the Settings page (DESIGN 5): a title and a column of setting rows.
Rectangle {
    id: root

    property string title: ""
    default property alias content: rows.data

    implicitHeight: column.implicitHeight + 2 * Theme.metrics.spaceL
    radius: Theme.metrics.radiusM
    color: Theme.colors.bgCard
    border.width: Theme.metrics.borderPx
    border.color: Theme.colors.borderSubtle

    Column {
        id: column

        x: Theme.metrics.spaceL
        y: Theme.metrics.spaceL
        width: root.width - 2 * Theme.metrics.spaceL
        spacing: Theme.metrics.spaceM

        CpText {
            objectName: "cardHeading"
            width: parent.width
            text: root.title
            typeStyle: "h2"
            elide: Text.ElideRight
            Accessible.role: Accessible.Heading
            Accessible.name: root.title
        }

        Column {
            id: rows

            width: parent.width
            spacing: Theme.metrics.spaceM
        }
    }
}
