pragma ComponentBehavior: Bound
import QtQuick
import BoostPit.Bridge 1.0
import "../components"

// First-run and game-folder dialog (DESIGN 6.8, T-017). The logic lives in the FirstRun
// controller (stage, message, candidates); this file only shows the current stage:
//   mods      choose the mod folder (suggestion pre-filled)
//   detecting the game is being searched (UI stays usable)
//   choose    several installations found: pick one
//   manual    nothing found: choose the game folder by hand
//   missing   the saved game folder is gone: detect again / choose / continue without game
//   quit      the mod folder was declined: closing notice
CpDialog {
    id: root

    // The FirstRunController instance (FirstRun singleton in the app).
    property var controller: null
    readonly property string stage: root.controller ? root.controller.stage : "idle"
    readonly property bool wanted: root.controller ? root.controller.active : false
    readonly property bool confirming: root.controller ? root.controller.confirmPending : false
    readonly property bool fromSettings: root.controller ? root.controller.fromSettings : false
    property int selectedIndex: -1
    // True while the folder chooser fills the mod folder field instead of choosing the game.
    property bool pickingMods: false
    // True while the "New folder..." name row is shown.
    property bool creatingFolder: false

    function titleFor(stage: string): string {
        switch (stage) {
        case "mods":
            return qsTr("Mod folder");
        case "detecting":
            return qsTr("Looking for the game");
        case "choose":
            return qsTr("Select the game");
        case "manual":
            return qsTr("Game folder");
        case "missing":
            return qsTr("Game folder not found");
        default:
            return qsTr("Setup");
        }
    }

    function actionsFor(stage: string, confirming: bool, fromSettings: bool): var {
        switch (stage) {
        case "mods":
            if (confirming) {
                return [
                    {key: "back", text: qsTr("Back"), role: "reject", variant: "secondary"},
                    {key: "force", text: qsTr("Use anyway"), role: "accept", variant: "primary"}
                ];
            }
            return [
                {key: "cancel", text: qsTr("Cancel"), role: "reject", variant: "secondary"},
                {key: "ok", text: qsTr("OK"), role: "accept", variant: "primary"}
            ];
        case "detecting":
            return [{key: "stop", text: qsTr("Cancel"), role: "reject", variant: "secondary"}];
        case "choose":
            // A run started from Settings can be cancelled; the first run cannot.
            return fromSettings ? [
                {key: "cancel", text: qsTr("Cancel"), role: "reject", variant: "secondary"},
                {key: "choose", text: qsTr("Choose folder..."), role: "action", variant: "secondary"},
                {key: "use", text: qsTr("Use this game"), role: "accept", variant: "primary"}
            ] : [
                {key: "choose", text: qsTr("Choose folder..."), role: "action", variant: "secondary"},
                {key: "use", text: qsTr("Use this game"), role: "accept", variant: "primary"}
            ];
        case "manual":
            return [
                {key: "continue", text: qsTr("Continue without game"), role: "reject", variant: "secondary"},
                {key: "detect", text: qsTr("Detect again"), role: "action", variant: "secondary"},
                {key: "choose", text: qsTr("Choose folder..."), role: "accept", variant: "primary"}
            ];
        case "missing":
            return [
                {key: "continue", text: qsTr("Continue without game"), role: "reject", variant: "secondary"},
                {key: "choose", text: qsTr("Choose folder..."), role: "action", variant: "secondary"},
                {key: "detect", text: qsTr("Detect again"), role: "accept", variant: "primary"}
            ];
        case "quit":
            return [{key: "quit", text: qsTr("OK"), role: "accept", variant: "primary"}];
        default:
            return [];
        }
    }

    // Opens the dialog while the setup needs it; called after every close and stage change.
    function sync(): void {
        if (root.wanted && !root.visible)
            root.open();
        else if (!root.wanted && root.visible)
            root.close();
    }

    // Creates the named folder inside the folder of the mod field (checks: FirstRun controller).
    function createFolder(): void {
        if (!root.controller)
            return;
        const made = root.controller.createModsSubfolder(modsField.text, newFolderField.text);
        if (made !== "") {
            modsField.text = made;
            newFolderField.text = "";
            root.creatingFolder = false;
        }
    }

    // The folder chooser item (null until the first use).
    readonly property var picker: pickerLoader.item

    function openPicker(forMods: bool): void {
        root.pickingMods = forMods;
        // The native folder dialog module is loaded on the first use only.
        if (root.picker)
            root.picker.open();
        else
            pickerLoader.active = true;
    }

    title: root.titleFor(root.stage)
    iconName: root.stage === "missing" || root.stage === "quit" ? "warning" : "folder-open"
    iconColor: root.stage === "missing" || root.stage === "quit" ? Theme.colors.warning400 : Theme.colors.blue400
    preferredWidth: 560
    actions: root.actionsFor(root.stage, root.confirming, root.fromSettings)
    acceptEnabled: root.stage !== "choose" || root.selectedIndex >= 0

    onStageChanged: {
        root.selectedIndex = -1;
        root.creatingFolder = false;
        // A later run (Settings) starts from the saved folder, not from an old entry.
        if (root.stage === "mods" && root.controller)
            modsField.text = root.controller.modsSuggestion;
        Qt.callLater(root.sync);
    }
    onConfirmingChanged: Qt.callLater(root.sync)
    onWantedChanged: Qt.callLater(root.sync)
    onClosed: Qt.callLater(root.sync)
    Component.onCompleted: Qt.callLater(root.sync)

    onActionTriggered: key => {
        const c = root.controller;
        if (!c)
            return;
        switch (key) {
        case "ok":
            c.submitModsFolder(modsField.text);
            break;
        case "force":
            c.confirmModsFolder();
            break;
        case "back":
            c.declineModsFolder();
            break;
        case "cancel":
            c.cancelSetup();
            break;
        case "use":
            c.selectCandidate(root.selectedIndex);
            break;
        case "choose":
            Qt.callLater(root.openPicker, false);
            break;
        case "stop":
            c.cancelDetection();
            break;
        case "detect":
            c.detectAgain();
            break;
        case "continue":
            c.continueWithoutGame();
            break;
        case "quit":
            c.confirmQuit();
            break;
        }
    }

    CpText {
        objectName: "introText"
        width: parent.width
        wrapMode: Text.Wrap
        text: {
            switch (root.stage) {
            case "mods":
                return qsTr("Where should %1 keep your mods? You can accept the suggestion.").arg(App.appName);
            case "detecting":
                return qsTr("Searching your Steam libraries...");
            case "choose":
                return qsTr("The game was found in several places. Which one do you want to use?");
            case "manual":
                return qsTr("Choose the game folder, the one that contains the 'UNION' folder.");
            case "missing":
                return qsTr("Your mods are safe and nothing was changed.");
            default:
                return "";
            }
        }
    }

    Row {
        visible: root.stage === "mods"
        width: parent.width
        spacing: Theme.metrics.spaceS

        CpTextField {
            id: modsField

            objectName: "modsField"
            width: parent.width - browseButton.width - parent.spacing
            text: root.controller ? root.controller.modsSuggestion : ""
            placeholderText: qsTr("Mod folder")
            onAccepted: root.controller.submitModsFolder(modsField.text)
        }

        CpButton {
            id: browseButton

            objectName: "browseMods"
            text: qsTr("Browse...")
            onClicked: root.openPicker(true)
        }
    }

    CpButton {
        objectName: "newFolderButton"
        visible: root.stage === "mods" && !root.confirming
        text: qsTr("New folder...")
        variant: "secondary"
        onClicked: root.creatingFolder = !root.creatingFolder
    }

    Row {
        objectName: "newFolderRow"
        visible: root.stage === "mods" && !root.confirming && root.creatingFolder
        width: parent.width
        spacing: Theme.metrics.spaceS

        CpTextField {
            id: newFolderField

            objectName: "newFolderField"
            width: parent.width - createButton.width - parent.spacing
            placeholderText: qsTr("Name of the new folder")
            onAccepted: root.createFolder()
        }

        CpButton {
            id: createButton

            objectName: "createFolderButton"
            text: qsTr("Create")
            onClicked: root.createFolder()
        }
    }

    Repeater {
        model: root.stage === "choose" && root.controller ? root.controller.candidates : []

        CpButton {
            id: candidate

            required property var modelData
            required property int index

            objectName: "candidate_" + candidate.index
            width: parent.width
            text: candidate.modelData.path + "  (" + candidate.modelData.kind + ")"
            variant: root.selectedIndex === candidate.index ? "primary" : "secondary"
            onClicked: root.selectedIndex = candidate.index
        }
    }

    CpText {
        objectName: "messageText"
        visible: text !== ""
        width: parent.width
        wrapMode: Text.Wrap
        color: root.stage === "quit" || root.stage === "missing" ? Theme.colors.warning400 : Theme.colors.danger400
        text: root.controller ? root.controller.message : ""
    }

    Loader {
        id: pickerLoader

        objectName: "folderPickerLoader"
        active: false
        source: "FolderPicker.qml"
        onStatusChanged: {
            if (pickerLoader.status === Loader.Error) {
                // Show and log the problem, and allow a new attempt on the next click.
                if (root.controller)
                    root.controller.reportPickerError();
                pickerLoader.active = false;
            }
        }
        onLoaded: {
            pickerLoader.item.title = Qt.binding(() => root.pickingMods ? qsTr("Choose the mod folder") : qsTr("Choose the game folder"));
            pickerLoader.item.chosen.connect(url => {
                const path = root.controller.pathFromUrl(url);
                if (root.pickingMods)
                    modsField.text = path;
                else
                    root.controller.chooseFolder(path);
            });
            root.picker.open();
        }
    }
}
