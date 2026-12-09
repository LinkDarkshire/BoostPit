pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import QtQuick.Layouts
import BoostPit.Bridge 1.0
import "components"
import "dialogs"
import "shell"

// Main window of the app (DESIGN 5): header with tabs, page area, bottom bar, status line.
ApplicationWindow {
    id: window

    // Pages are created on first use; Browse and Settings are built asynchronously.
    property var visited: [true, false, false]

    function syncCompact(): void {
        Theme.setCompact(window.height <= 800);
    }

    function showTab(index: int): void {
        const copy = window.visited.slice();
        copy[index] = true;
        window.visited = copy;
    }

    visible: true
    width: 1280
    height: 800
    minimumWidth: Theme.metrics.minWindowW
    minimumHeight: Theme.metrics.minWindowH
    title: App.appName
    color: Theme.colors.bgSurface

    onHeightChanged: window.syncCompact()
    Component.onCompleted: window.syncCompact()

    Connections {
        target: App

        function onCurrentTabChanged(): void {
            window.showTab(App.currentTab);
        }
    }

    header: HeaderBar {
        objectName: "headerBar"
        tabs: [qsTr("Installed"), qsTr("Browse"), qsTr("Settings")]
        currentIndex: App.currentTab
        onTabRequested: index => App.setCurrentTab(index)
        onRefreshRequested: {
            if (App.currentTab === 1)
                Browser.refresh();
        }
        onSearchRequested: {
            App.setCurrentTab(1);
            Qt.callLater(() => {
                const page = pages.itemAt(1);
                if (page && page.item)
                    page.item.focusSearch();
            });
        }
    }

    footer: Column {
        objectName: "footerColumn"

        BottomBar {
            objectName: "bottomBar"
            width: parent.width
        }

        StatusLine {
            objectName: "statusLine"
            width: parent.width
            visible: !Theme.compact
            height: visible ? implicitHeight : 0
        }
    }

    StackLayout {
        anchors.fill: parent
        currentIndex: App.currentTab

        Repeater {
            id: pages

            model: ["pages/InstalledPage.qml", "pages/BrowsePage.qml", "pages/SettingsPage.qml"]

            Loader {
                id: pageLoader

                required property string modelData
                required property int index

                objectName: "page_" + pageLoader.index
                active: window.visited[pageLoader.index]
                asynchronous: pageLoader.index > 0
                source: pageLoader.modelData
            }
        }
    }

    Shortcut {
        sequences: ["Ctrl+Tab"]
        onActivated: App.nextTab()
    }

    Shortcut {
        sequences: ["Ctrl+Shift+Tab", "Ctrl+Backtab"]
        onActivated: App.previousTab()
    }

    Shortcut {
        sequence: "Ctrl+1"
        onActivated: App.setCurrentTab(0)
    }

    Shortcut {
        sequence: "Ctrl+2"
        onActivated: App.setCurrentTab(1)
    }

    Shortcut {
        sequence: "Ctrl+3"
        onActivated: App.setCurrentTab(2)
    }

    DialogHost {
        objectName: "dialogHost"
    }

    // The setup dialog is created when the first run needs it (never on a normal start) and
    // stays loaded afterwards.
    Loader {
        id: gameFolderLoader

        // Latched: set once the setup is needed, never reset.
        property bool needed: false

        objectName: "gameFolderLoader"
        Component.onCompleted: gameFolderLoader.needed = FirstRun.active
        active: gameFolderLoader.needed

        Connections {
            target: FirstRun

            function onStageChanged(): void {
                if (FirstRun.active)
                    gameFolderLoader.needed = true;
            }
        }

        sourceComponent: GameFolderDialog {
            objectName: "gameFolderDialog"
            controller: FirstRun
        }
    }
}
