pragma ComponentBehavior: Bound
import QtQuick
import BoostPit.Bridge 1.0
import "../components"

// Component gallery for development, tests and screenshots (DESIGN 6). Shows every component
// in all states (normal, hover, pressed, disabled, focus, checked). Not part of the app menu.
Rectangle {
    id: root

    readonly property var chipModel: [
        {key: "all", text: "All", count: 24},
        {key: "skin", text: "Skins", iconName: "cat-skin", count: 9},
        {key: "hud", text: "HUD", iconName: "cat-hud", count: 3},
        {key: "track", text: "Tracks", iconName: "cat-track", count: 5},
        {key: "sound", text: "Sound", iconName: "cat-sound", count: 4},
        {key: "other1", text: "Gameplay"},
        {key: "other2", text: "Characters"},
        {key: "other3", text: "Vehicles"},
        {key: "other4", text: "Textures"},
        {key: "other5", text: "Music"},
        {key: "other6", text: "Voices"},
        {key: "none", text: "Uncategorized"}
    ]
    // Optional QAbstractItemModel for the CpTreeView sample (set from Python).
    property var treeModel: null
    readonly property var buttonVariants: ["secondary", "primary", "accentOutline", "danger", "ghost"]
    readonly property var buttonStates: ["", "hover", "pressed", "focus", "disabled"]
    readonly property var iconNames: ["search", "refresh", "save", "launch", "install", "update", "delete", "edit", "folder-open", "settings", "filter", "sort", "view-grid", "view-list", "close", "check", "chevron-left", "chevron-right", "chevron-down", "external-link", "drag-handle", "more", "info", "warning", "error", "question", "success", "offline", "like", "eye", "download", "type-pak", "type-ue4ss", "cat-skin", "cat-hud", "cat-track", "cat-sound", "cat-other"]

    color: Theme.colors.bgSurface
    implicitWidth: 1280
    implicitHeight: content.implicitHeight + 2 * Theme.metrics.spaceL

    Column {
        id: content

        x: Theme.metrics.spaceL
        y: Theme.metrics.spaceL
        width: root.width - 2 * Theme.metrics.spaceL
        spacing: Theme.metrics.spaceM

        CpText {
            text: qsTr("%1 component gallery").arg(App.appName)
            typeStyle: "display"
        }

        AccentLine {
            width: parent.width
        }

        CpText {
            text: "Icons (tones: normal, secondary, disabled, active, onGold)"
            typeStyle: "h2"
        }

        Flow {
            width: parent.width
            spacing: Theme.metrics.spaceS

            Repeater {
                model: root.iconNames

                CpIcon {
                    required property string modelData
                    required property int index

                    name: modelData
                    size: 24
                    tone: ["normal", "secondary", "disabled", "active"][index % 4]
                }
            }

            Rectangle {
                width: 32
                height: 32
                color: Theme.colors.gold400

                CpIcon {
                    anchors.centerIn: parent
                    name: "install"
                    size: 24
                    tone: "onGold"
                }
            }
        }

        CpText {
            text: "Buttons: normal, hover, pressed, focus, disabled"
            typeStyle: "h2"
        }

        Repeater {
            model: root.buttonVariants

            Row {
                id: variantRow

                required property string modelData

                spacing: Theme.metrics.spaceL

                Repeater {
                    model: root.buttonStates

                    CpButton {
                        required property string modelData

                        variant: variantRow.modelData
                        text: variantRow.modelData
                        iconName: "save"
                        forceState: modelData === "disabled" ? "" : modelData
                        enabled: modelData !== "disabled"
                    }
                }

                CpButton {
                    variant: variantRow.modelData
                    iconName: "settings"
                    Accessible.name: "Settings"
                }
            }
        }

        CpText {
            text: "SpeedButton (CTA): normal, hover, pressed, focus, disabled"
            typeStyle: "h2"
        }

        Row {
            spacing: Theme.metrics.spaceXl

            Repeater {
                model: root.buttonStates

                SpeedButton {
                    required property string modelData

                    text: qsTr("Save & Launch")
                    iconName: "launch"
                    forceState: modelData === "disabled" ? "" : modelData
                    enabled: modelData !== "disabled"
                }
            }
        }

        CpText {
            text: "ToggleSwitch: OFF, ON, hover, focus, disabled OFF, disabled ON"
            typeStyle: "h2"
        }

        Row {
            spacing: Theme.metrics.spaceL

            ToggleSwitch {
                Accessible.name: "Mod A"
            }
            ToggleSwitch {
                checked: true
                Accessible.name: "Mod B"
            }
            ToggleSwitch {
                forceState: "hover"
                Accessible.name: "Mod C"
            }
            ToggleSwitch {
                checked: true
                forceState: "focus"
                Accessible.name: "Mod D"
            }
            ToggleSwitch {
                enabled: false
                Accessible.name: "Mod E"
            }
            ToggleSwitch {
                enabled: false
                checked: true
                Accessible.name: "Mod F"
            }
        }

        CpText {
            text: "Chip: normal, hover, checked, focus, disabled"
            typeStyle: "h2"
        }

        Row {
            spacing: Theme.metrics.spaceM

            Chip {
                text: "Skins"
                iconName: "cat-skin"
                count: 9
            }
            Chip {
                text: "Skins"
                iconName: "cat-skin"
                count: 9
                forceState: "hover"
            }
            Chip {
                text: "Skins"
                iconName: "cat-skin"
                count: 9
                checked: true
            }
            Chip {
                text: "Skins"
                iconName: "cat-skin"
                count: 9
                forceState: "focus"
            }
            Chip {
                text: "Skins"
                iconName: "cat-skin"
                count: 9
                enabled: false
            }
        }

        CpText {
            text: "ChipBar: 12 chips in 600 px with overflow menu (+N)"
            typeStyle: "h2"
        }

        ChipBar {
            id: chipBar

            width: 600
            model: root.chipModel
        }

        CpText {
            text: "Badges"
            typeStyle: "h2"
        }

        Row {
            spacing: Theme.metrics.spaceM

            Badge {
                kind: "update"
                text: qsTr("UPDATE")
            }
            Badge {
                kind: "conflict"
                text: qsTr("CONFLICT")
            }
            Badge {
                kind: "invalid"
                text: qsTr("INVALID")
            }
            Badge {
                kind: "unchecked"
                text: qsTr("UNCHECKED")
            }
            Badge {
                kind: "installed"
                text: qsTr("INSTALLED")
            }
            Badge {
                kind: "wip"
                text: qsTr("WIP")
            }
        }

        CpText {
            text: "SpeedLines (seeds a, b, c, header)"
            typeStyle: "h2"
        }

        Row {
            spacing: Theme.metrics.spaceM

            Repeater {
                model: ["a", "b", "c", "header"]

                Rectangle {
                    required property string modelData

                    width: 220
                    height: 56
                    color: Theme.colors.bgBase

                    SpeedLines {
                        anchors.fill: parent
                        seed: parent.modelData
                    }
                }
            }
        }

        CpText {
            text: "Inputs: text field, search field, text area, combo box, spin box, check boxes"
            typeStyle: "h2"
        }

        Flow {
            width: parent.width
            spacing: Theme.metrics.spaceL

            CpTextField {
                width: 200
                placeholderText: "Text field"
            }
            CpTextField {
                width: 200
                text: "With text"
            }
            CpTextField {
                width: 200
                text: "Disabled"
                enabled: false
            }
            CpSearchField {
                width: 220
                text: "neon"
            }
            CpComboBox {
                width: 160
                model: ["First", "Second", "Third"]
            }
            CpSpinBox {
                value: 4
            }
            CpCheckBox {
                text: "Checked"
                checked: true
            }
            CpCheckBox {
                text: "Unchecked"
            }
            CpCheckBox {
                text: "Disabled"
                enabled: false
            }
        }

        CpTextArea {
            width: 420
            placeholderText: "Text area"
        }

        CpText {
            text: "List, tree, progress, menu, tooltip"
            typeStyle: "h2"
        }

        Row {
            spacing: Theme.metrics.spaceL

            CpListView {
                id: sampleList

                width: 240
                height: 4 * Theme.metrics.rowH
                model: ["Installed mods", "Browse mods", {text: "Settings"}, "Credits", "Fifth entry", "Sixth entry"]
                currentIndex: 1
            }

            CpTreeView {
                visible: root.treeModel !== null
                width: 240
                height: 4 * Theme.metrics.rowH
                model: root.treeModel
            }

            Column {
                spacing: Theme.metrics.spaceM
                width: 240

                CpProgressBar {
                    width: parent.width
                    from: 0
                    to: 1
                    value: 0.6
                }
                CpProgressBar {
                    width: parent.width
                    indeterminate: true
                }
                CpButton {
                    text: "Menu"
                    iconName: "more"
                    onClicked: sampleMenu.popup()

                    CpMenu {
                        id: sampleMenu

                        CpMenuItem {
                            text: "Edit"
                            iconName: "edit"
                        }
                        CpMenuItem {
                            text: "Checked entry"
                            checkable: true
                            checked: true
                        }
                        CpMenuItem {
                            text: "Delete"
                            iconName: "delete"
                            destructive: true
                        }
                    }
                }
                CpButton {
                    id: tipButton

                    text: "Hover for tooltip"
                    variant: "ghost"

                    CpToolTip {
                        visible: tipButton.hovered
                        text: "Tooltip text (plain)"
                    }
                }
            }

            EmptyState {
                width: 300
                height: 200
                iconName: "offline"
                title: "You are offline"
                text: "Check your connection and try again."
                actionText: "Retry"
            }
        }

        CpText {
            text: "Dialogs"
            typeStyle: "h2"
        }

        Row {
            spacing: Theme.metrics.spaceM

            CpButton {
                text: "CpDialog"
                onClicked: sampleDialog.open()
            }
            CpButton {
                text: "Message"
                onClicked: sampleMessage.showMessage("warning", "Careful", "Something needs your attention.", "details line 1\ndetails line 2")
            }
            CpButton {
                text: "Question"
                onClicked: sampleMessage.showQuestion("gallery", "Delete mod?", "This cannot be undone.", ["Delete", "Keep"])
            }
        }

        CpDialog {
            id: sampleDialog

            title: "Sample dialog"
            iconName: "settings"

            CpTextField {
                width: parent.width
                placeholderText: "Name"
            }
        }

        MessageDialog {
            id: sampleMessage
        }

        CpText {
            text: "Mod cards: ON, OFF, hover, selected, focus"
            typeStyle: "h2"
        }

        Row {
            spacing: Theme.metrics.spaceM

            Repeater {
                model: [
                    {active: true, hover: false, selected: false, focus: false},
                    {active: false, hover: false, selected: false, focus: false},
                    {active: true, hover: true, selected: false, focus: false},
                    {active: true, hover: false, selected: true, focus: false},
                    {active: true, hover: false, selected: false, focus: true}
                ]

                ModCardBase {
                    id: card

                    required property var modelData
                    required property int index

                    title: "Neon Racer Skin with a really long name that wraps"
                    subtitle: "by Author - v1.2"
                    previewSeed: "card" + card.index
                    categoryIcon: "cat-skin"
                    active: card.modelData.active
                    forceHover: card.modelData.hover
                    selected: card.modelData.selected
                    forceFocus: card.modelData.focus

                    badges: [
                        Badge {
                            kind: "update"
                            text: qsTr("UPDATE")
                        }
                    ]
                    imageOverlay: [
                        Chip {
                            text: "Skins"
                            iconName: "cat-skin"
                            enabled: false
                        }
                    ]
                    footer: [
                        CpText {
                            anchors.verticalCenter: parent.verticalCenter
                            text: "PAK"
                            typeStyle: "caption"
                            color: Theme.colors.textSecondary
                        },
                        ToggleSwitch {
                            anchors.right: parent.right
                            anchors.verticalCenter: parent.verticalCenter
                            checked: card.active
                            Accessible.name: card.title
                        }
                    ]
                }
            }
        }
    }
}
