pragma ComponentBehavior: Bound
import QtQuick
import BoostPit.Bridge 1.0
import "../components"

// Header of the main window (DESIGN 6.1): logo mark, title, tabs, refresh and search actions,
// ambient speed lines in the right third and the accent line at the bottom.
Rectangle {
    id: root

    property var tabs: []
    property int currentIndex: 0
    // Below this width the icon actions move into the "more" menu (DESIGN 5).
    readonly property bool narrow: width < 1100
    readonly property alias tabBar: tabBar

    signal tabRequested(int index)
    signal refreshRequested
    signal searchRequested

    implicitHeight: Theme.metrics.headerH
    color: Theme.colors.bgBase

    SpeedLines {
        objectName: "headerSpeedLines"
        x: root.width * 2 / 3
        width: root.width / 3
        height: root.height - accent.height
        seed: "header"
        animated: App.busy || App.activityRunning
        maxAlpha: 0.35
    }

    Image {
        id: logo

        objectName: "headerLogo"
        x: Theme.metrics.spaceL
        anchors.verticalCenter: parent.verticalCenter
        width: 32
        height: 32
        source: "image://logo/mark-small"
        sourceSize: Qt.size(64, 64)
        smooth: true
    }

    CpText {
        id: title

        x: logo.x + logo.width + Theme.metrics.spaceS
        anchors.verticalCenter: parent.verticalCenter
        text: App.appName
        typeStyle: "h1"
    }

    SpeedTabBar {
        id: tabBar

        objectName: "tabBar"
        x: title.x + title.width + Theme.metrics.spaceXl
        anchors.verticalCenter: parent.verticalCenter
        tabs: root.tabs
        currentIndex: root.currentIndex
        onTabRequested: index => root.tabRequested(index)
    }

    Row {
        id: actions

        anchors.right: parent.right
        anchors.rightMargin: Theme.metrics.spaceL
        anchors.verticalCenter: parent.verticalCenter
        spacing: Theme.metrics.spaceXs

        CpButton {
            objectName: "refreshButton"
            visible: !root.narrow
            variant: "ghost"
            iconName: "refresh"
            Accessible.name: qsTr("Refresh")
            onClicked: root.refreshRequested()
        }

        CpButton {
            objectName: "searchButton"
            visible: !root.narrow
            variant: "ghost"
            iconName: "search"
            Accessible.name: qsTr("Search")
            onClicked: root.searchRequested()
        }

        CpButton {
            id: moreButton

            objectName: "moreButton"
            variant: "ghost"
            iconName: "more"
            Accessible.name: qsTr("More")
            onClicked: moreMenu.popup(moreButton, moreButton.width - moreMenu.width, moreButton.height + Theme.metrics.spaceXs)
        }
    }

    CpMenu {
        id: moreMenu

        objectName: "moreMenu"

        CpMenuItem {
            visible: root.narrow
            height: visible ? implicitHeight : 0
            text: qsTr("Refresh")
            iconName: "refresh"
            onTriggered: root.refreshRequested()
        }
        CpMenuItem {
            visible: root.narrow
            height: visible ? implicitHeight : 0
            text: qsTr("Search")
            iconName: "search"
            onTriggered: root.searchRequested()
        }
        CpMenuItem {
            text: qsTr("About %1").arg(App.appName)
            iconName: "info"
            onTriggered: App.openExternal(App.sourceUrl)
        }
    }

    AccentLine {
        id: accent

        anchors.bottom: parent.bottom
        width: parent.width
    }
}
