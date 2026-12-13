pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import BoostPit.Bridge 1.0
import "../components"
import "../settings"

// Settings page (DESIGN 5, ARCHITEKTUR 5.12 and 17.2a): one column, at most 760 px wide,
// centered, in section cards: Folders, Content, Updates, Performance, Logs. All logic lives in
// the Settings controller and in App (performance profile); this file only shows state.
Item {
    id: root

    readonly property var profile: App.profile
    readonly property var profileChoices: [
        {key: "light", text: qsTr("Light"), hint: qsTr("For the Steam Deck and slower PCs: less memory, calmer visuals, fewer background tasks.")},
        {key: "balanced", text: qsTr("Balanced"), hint: qsTr("Recommended for most PCs: a good mix of speed and memory use.")},
        {key: "full", text: qsTr("Full"), hint: qsTr("For fast PCs: everything on, with more preloading.")}
    ]
    readonly property var preloadChoices: [
        {key: 0, text: qsTr("Off")},
        {key: 1, text: qsTr("Normal")},
        {key: 2, text: qsTr("Extended")}
    ]
    readonly property var homeChoices: [
        {key: "on_click", text: qsTr("On click")},
        {key: "automatic", text: qsTr("Automatic")}
    ]
    readonly property var audioChoices: [
        {key: "system", text: qsTr("System player")},
        {key: "builtin", text: qsTr("Built-in player")}
    ]

    // Index of the entry with this key in a choice list (-1 if missing).
    function indexOfKey(list: var, key: var): int {
        for (let i = 0; i < list.length; i++) {
            if (list[i].key === key)
                return i;
        }
        return -1;
    }

    // Choices of the profile box; "Custom" is only listed while it is the current state.
    function profileModel(): var {
        const list = root.profileChoices.slice();
        if (root.profile.name === "custom")
            list.push({key: "custom", text: qsTr("Custom"), hint: ""});
        return list;
    }

    function profileLabel(): string {
        const entry = root.profileModel()[root.indexOfKey(root.profileModel(), root.profile.name)];
        const name = entry ? entry.text : "";
        return root.profile.autoSelected ? qsTr("%1 (automatically selected)").arg(name) : name;
    }

    // Image cache sizes (MB) of the presets plus the current value if it differs.
    function cacheSizes(): var {
        const sizes = Settings.cacheSizePresets.slice();
        if (sizes.indexOf(root.profile.imageCacheMb) < 0) {
            sizes.push(root.profile.imageCacheMb);
            sizes.sort((a, b) => a - b);
        }
        return sizes;
    }

    Flickable {
        id: flick

        objectName: "settingsFlick"
        anchors.fill: parent
        clip: true
        contentWidth: width
        contentHeight: column.height + 2 * Theme.metrics.spaceL
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: CpScrollBar {}

        Column {
            id: column

            objectName: "settingsColumn"
            x: Math.max(Theme.metrics.spaceL, (flick.width - width) / 2)
            y: Theme.metrics.spaceL
            width: Math.min(760, flick.width - 2 * Theme.metrics.spaceL)
            spacing: Theme.metrics.spaceL

            SettingsCard {
                objectName: "foldersCard"
                width: parent.width
                title: qsTr("Folders")

                SettingRow {
                    objectName: "modsFolderRow"
                    width: parent.width
                    title: qsTr("Mods folder")
                    description: Settings.modsFolder !== "" ? Settings.modsFolder : qsTr("Not set")

                    CpButton {
                        objectName: "changeModsButton"
                        text: qsTr("Change...")
                        Accessible.name: qsTr("Change the mods folder")
                        onClicked: Settings.changeModsFolder()
                    }
                }

                SettingRow {
                    objectName: "gameFolderRow"
                    width: parent.width
                    title: qsTr("Game folder")
                    description: Settings.gameFolder !== "" ? Settings.gameFolder : qsTr("Not set")

                    CpButton {
                        objectName: "detectGameButton"
                        text: qsTr("Detect again")
                        Accessible.name: qsTr("Detect the game folder again")
                        onClicked: Settings.detectGame()
                    }
                }

                CpText {
                    objectName: "settingsNotice"
                    visible: text !== ""
                    width: parent.width
                    text: Settings.notice
                    wrapMode: Text.Wrap
                    color: Theme.colors.warning400
                }
            }

            SettingsCard {
                objectName: "contentCard"
                width: parent.width
                title: qsTr("Content")

                SettingRow {
                    width: parent.width
                    title: qsTr("Hide sensitive content")
                    description: qsTr("Removes entries that GameBanana marks as sensitive from Browse, search and Featured.")

                    ToggleSwitch {
                        id: hideSwitch

                        objectName: "hideSensitiveSwitch"
                        checked: Settings.hideSensitive
                        Accessible.name: qsTr("Hide sensitive content")
                        onToggled: Settings.setHideSensitive(hideSwitch.checked)

                        Binding {
                            target: hideSwitch
                            property: "checked"
                            value: Settings.hideSensitive
                        }
                    }
                }

                SettingRow {
                    width: parent.width
                    title: qsTr("Blur sensitive previews")
                    description: qsTr("Covers the preview image of sensitive entries. The warning stays visible.")

                    ToggleSwitch {
                        id: blurSwitch

                        objectName: "blurSensitiveSwitch"
                        checked: Settings.blurSensitive
                        Accessible.name: qsTr("Blur sensitive previews")
                        onToggled: Settings.setBlurSensitive(blurSwitch.checked)

                        Binding {
                            target: blurSwitch
                            property: "checked"
                            value: Settings.blurSensitive
                        }
                    }
                }
            }

            SettingsCard {
                objectName: "updatesCard"
                width: parent.width
                title: qsTr("Updates")

                SettingRow {
                    width: parent.width
                    title: qsTr("Check for app updates")
                    description: qsTr("Looks for a newer %1 release once at start. Takes effect at the next start.").arg(App.appName)

                    ToggleSwitch {
                        id: updatesSwitch

                        objectName: "appUpdatesSwitch"
                        checked: Settings.checkAppUpdates
                        Accessible.name: qsTr("Check for app updates")
                        onToggled: Settings.setCheckAppUpdates(updatesSwitch.checked)

                        Binding {
                            target: updatesSwitch
                            property: "checked"
                            value: Settings.checkAppUpdates
                        }
                    }
                }
            }

            SettingsCard {
                objectName: "performanceCard"
                width: parent.width
                title: qsTr("Performance")

                SettingRow {
                    width: parent.width
                    title: qsTr("Performance profile")
                    description: qsTr("Sets all switches below at once. Changing a single switch makes the profile Custom.")

                    CpComboBox {
                        id: profileBox

                        objectName: "profileBox"
                        width: 280
                        textRole: "text"
                        model: root.profileModel()
                        currentIndex: root.indexOfKey(root.profileModel(), root.profile.name)
                        displayText: root.profileLabel()
                        Accessible.name: qsTr("Performance profile")
                        onActivated: index => {
                            const key = root.profileModel()[index].key;
                            if (key !== "custom")
                                App.chooseProfile(key);
                        }
                    }
                }

                Repeater {
                    model: root.profileChoices

                    CpText {
                        id: hintText

                        required property var modelData

                        objectName: "profileHint_" + hintText.modelData.key
                        width: column.width - 2 * Theme.metrics.spaceL
                        text: qsTr("%1: %2").arg(hintText.modelData.text).arg(hintText.modelData.hint)
                        typeStyle: "small"
                        color: root.profile.name === hintText.modelData.key ? Theme.colors.textPrimary : Theme.colors.textSecondary
                        wrapMode: Text.Wrap
                    }
                }

                SettingRow {
                    width: parent.width
                    title: qsTr("Animations")
                    description: qsTr("Off keeps only progress indicators moving.")

                    ToggleSwitch {
                        id: animationsSwitch

                        objectName: "animationsSwitch"
                        checked: root.profile.animations === "on"
                        Accessible.name: qsTr("Animations")
                        onToggled: App.setProfileSwitch("animations", animationsSwitch.checked ? "on" : "reduced")

                        Binding {
                            target: animationsSwitch
                            property: "checked"
                            value: root.profile.animations === "on"
                        }
                    }
                }

                SettingRow {
                    width: parent.width
                    title: qsTr("Preload")
                    description: qsTr("Loads images and pages ahead of time. More preloading needs more memory and network traffic.")

                    CpComboBox {
                        id: preloadBox

                        objectName: "preloadBox"
                        width: 200
                        textRole: "text"
                        model: root.preloadChoices
                        currentIndex: root.profile.preloadScreens
                        Accessible.name: qsTr("Preload")
                        onActivated: index => Settings.setPreloadLevel(index)
                    }
                }

                SettingRow {
                    width: parent.width
                    title: qsTr("Image memory cache")
                    description: qsTr("Memory kept for preview images. Takes effect at once.")

                    CpComboBox {
                        id: cacheBox

                        objectName: "cacheBox"
                        width: 200
                        model: root.cacheSizes()
                        currentIndex: root.cacheSizes().indexOf(root.profile.imageCacheMb)
                        displayText: qsTr("%1 MB").arg(root.profile.imageCacheMb)
                        Accessible.name: qsTr("Image memory cache")
                        onActivated: index => App.setProfileSwitch("image_cache_mb", root.cacheSizes()[index])
                    }
                }

                SettingRow {
                    width: parent.width
                    title: qsTr("Automatic mod update check")
                    description: qsTr("Checks for mod updates at start. When off, mod updates are only checked on click. Takes effect at the next start.")

                    ToggleSwitch {
                        id: modUpdatesSwitch

                        objectName: "modUpdatesSwitch"
                        checked: root.profile.autoModUpdateCheck
                        Accessible.name: qsTr("Automatic mod update check")
                        onToggled: App.setProfileSwitch("auto_mod_update_check", modUpdatesSwitch.checked)

                        Binding {
                            target: modUpdatesSwitch
                            property: "checked"
                            value: root.profile.autoModUpdateCheck
                        }
                    }
                }

                SettingRow {
                    width: parent.width
                    title: qsTr("Parallel tasks")
                    description: qsTr("Image downloads, decodings and scans that may run at the same time.")

                    CpSpinBox {
                        id: parallelBox

                        objectName: "parallelBox"
                        from: 1
                        to: 8
                        value: root.profile.parallelTasks
                        Accessible.name: qsTr("Parallel tasks")
                        onValueModified: Settings.setParallelTasks(parallelBox.value)
                    }
                }

                SettingRow {
                    width: parent.width
                    title: qsTr("Visual effects")
                    description: qsTr("Shadows, glow and blur of decorative elements.")

                    ToggleSwitch {
                        id: effectsSwitch

                        objectName: "effectsSwitch"
                        checked: root.profile.visualEffects === "on"
                        Accessible.name: qsTr("Visual effects")
                        onToggled: App.setProfileSwitch("visual_effects", effectsSwitch.checked ? "on" : "reduced")

                        Binding {
                            target: effectsSwitch
                            property: "checked"
                            value: root.profile.visualEffects === "on"
                        }
                    }
                }

                SettingRow {
                    width: parent.width
                    title: qsTr("Home highlights")
                    description: qsTr("Whether Home loads highlights from the internet by itself or only on click. Takes effect the next time Home opens.")

                    CpComboBox {
                        id: homeBox

                        objectName: "homeBox"
                        width: 200
                        textRole: "text"
                        model: root.homeChoices
                        currentIndex: root.indexOfKey(root.homeChoices, root.profile.homeHighlights)
                        Accessible.name: qsTr("Home highlights")
                        onActivated: index => App.setProfileSwitch("home_highlights", root.homeChoices[index].key)
                    }
                }

                SettingRow {
                    width: parent.width
                    title: qsTr("Audio preview")
                    description: qsTr("The system player opens previews in your default audio app and needs no extra memory. The built-in player needs up to about 90 MB while playing and up to about 65 MB afterwards, until %1 closes. Takes effect at the next Play.").arg(App.appName)

                    CpComboBox {
                        id: audioBox

                        objectName: "audioBox"
                        width: 200
                        textRole: "text"
                        model: root.audioChoices
                        currentIndex: root.indexOfKey(root.audioChoices, root.profile.audioPlayer)
                        Accessible.name: qsTr("Audio preview")
                        onActivated: index => App.setProfileSwitch("audio_player", root.audioChoices[index].key)
                    }
                }

                Rectangle {
                    objectName: "restartHint"
                    visible: Settings.restartHint
                    width: parent.width
                    height: visible ? hintRow.implicitHeight + 2 * Theme.metrics.spaceM : 0
                    radius: Theme.metrics.radiusS
                    color: Theme.colors.bgSelected

                    Row {
                        id: hintRow

                        x: Theme.metrics.spaceM
                        anchors.verticalCenter: parent.verticalCenter
                        width: parent.width - 2 * Theme.metrics.spaceM
                        spacing: Theme.metrics.spaceM

                        CpText {
                            width: parent.width - restartButton.width - laterButton.width - 2 * parent.spacing
                            anchors.verticalCenter: parent.verticalCenter
                            text: qsTr("Restart %1 to free the memory used by the audio player.").arg(App.appName)
                            wrapMode: Text.Wrap
                        }

                        CpButton {
                            id: restartButton

                            objectName: "restartNowButton"
                            anchors.verticalCenter: parent.verticalCenter
                            text: qsTr("Restart now")
                            variant: "primary"
                            onClicked: Settings.restartNow()
                        }

                        CpButton {
                            id: laterButton

                            objectName: "restartLaterButton"
                            anchors.verticalCenter: parent.verticalCenter
                            text: qsTr("Later")
                            onClicked: Settings.dismissRestartHint()
                        }
                    }
                }
            }

            SettingsCard {
                objectName: "logsCard"
                width: parent.width
                title: qsTr("Logs")

                SettingRow {
                    width: parent.width
                    title: qsTr("Log files")
                    description: qsTr("Opens the folder with the log file. Useful when you report a problem.")

                    CpButton {
                        objectName: "openLogsButton"
                        text: qsTr("Open log folder")
                        Accessible.name: qsTr("Open the log folder")
                        onClicked: Settings.openLogFolder()
                    }
                }
            }
        }
    }
}
