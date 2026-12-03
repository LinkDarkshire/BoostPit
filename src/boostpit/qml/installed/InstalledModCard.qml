pragma ComponentBehavior: Bound
import QtQuick
import BoostPit.Bridge 1.0
import "../components"

// Mod card of the Installed page (DESIGN 6.4), based on ModCardBase: preview, status badges,
// category chip and source on the image, title, author/version, type and the ON/OFF switch.
// Every text comes from info.json and is shown as plain text (CpText default).
ModCardBase {
    id: root

    required property string folderName
    required property string name
    required property string author
    required property string version
    required property string categoryName
    required categoryIcon
    required property string modType
    required property bool modEnabled
    required property bool valid
    required property string errorText
    required property string previewUrl
    required property string placeholderSeed
    required property var badgeList
    required property string badgeReason
    required property string source
    required property bool hasConfig

    // Emitted for the context menu (right click, long tap, Menu key).
    signal contextMenuRequested

    function toggle(): void {
        if (root.valid)
            Installed.setEnabled(root.folderName, !root.modEnabled);
    }

    function badgeKind(badge: string): string {
        return badge.toLowerCase();
    }

    function badgeText(badge: string): string {
        switch (badge) {
        case "INVALID":
            return qsTr("INVALID");
        case "UPDATE":
            return qsTr("UPDATE");
        case "CONFLICT":
            return qsTr("CONFLICT");
        default:
            return qsTr("UNCHECKED");
        }
    }

    function sourceText(): string {
        switch (root.source) {
        case "gamebanana":
            return qsTr("GameBanana");
        case "nexus":
            return qsTr("Nexus Mods");
        default:
            return qsTr("Local");
        }
    }

    function sourceIcon(): string {
        switch (root.source) {
        case "gamebanana":
            return "download";
        case "nexus":
            return "external-link";
        default:
            return "folder-open";
        }
    }

    title: root.name
    subtitle: root.author !== "" ? qsTr("by %1 - v%2").arg(root.author).arg(root.version) : qsTr("v%1").arg(root.version)
    previewSource: root.previewUrl
    previewSeed: root.placeholderSeed
    categoryIcon: root.categoryIcon
    active: root.modEnabled
    implicitHeight: Theme.metrics.cardH

    Accessible.description: root.badgeReason

    Keys.onSpacePressed: root.toggle()
    Keys.onReturnPressed: Installed.editMod(root.folderName)
    Keys.onEnterPressed: Installed.editMod(root.folderName)
    Keys.onMenuPressed: root.contextMenuRequested()
    Keys.onPressed: event => {
        if (event.key === Qt.Key_F10 && (event.modifiers & Qt.ShiftModifier)) {
            root.contextMenuRequested();
            event.accepted = true;
        }
    }

    TapHandler {
        acceptedButtons: Qt.LeftButton
        onTapped: root.forceActiveFocus(Qt.MouseFocusReason)
        onDoubleTapped: Installed.editMod(root.folderName)
    }

    TapHandler {
        acceptedButtons: Qt.RightButton
        onTapped: {
            root.forceActiveFocus(Qt.MouseFocusReason);
            root.contextMenuRequested();
        }
    }

    TapHandler {
        acceptedDevices: PointerDevice.TouchScreen | PointerDevice.Stylus
        longPressThreshold: 0.6
        onLongPressed: root.contextMenuRequested()
    }

    CpToolTip {
        objectName: "cardTip"
        visible: root.hovered && text !== ""
        text: root.badgeReason
    }

    badges: [
        Repeater {
            model: root.badgeList

            Badge {
                id: badge

                required property string modelData

                kind: root.badgeKind(badge.modelData)
                text: root.badgeText(badge.modelData)
            }
        }
    ]

    imageOverlay: [
        Rectangle {
            objectName: "categoryChip"
            visible: root.categoryName !== ""
            x: Theme.metrics.spaceXs
            anchors.verticalCenter: parent.verticalCenter
            width: Math.min(chipRow.implicitWidth + 2 * Theme.metrics.spaceS, parent.width - sourceRow.width - 3 * Theme.metrics.spaceXs)
            height: Theme.metrics.chipH - Theme.metrics.spaceS
            radius: Theme.metrics.radiusS
            color: Theme.colors.imageScrim
            clip: true

            Row {
                id: chipRow

                anchors.verticalCenter: parent.verticalCenter
                x: Theme.metrics.spaceS
                spacing: Theme.metrics.spaceXs

                CpIcon {
                    anchors.verticalCenter: parent.verticalCenter
                    name: root.categoryIcon
                    size: 16
                    tone: "secondary"
                }

                CpText {
                    objectName: "categoryText"
                    anchors.verticalCenter: parent.verticalCenter
                    text: root.categoryName
                    typeStyle: "small"
                    color: Theme.colors.textPrimary
                }
            }
        },
        Row {
            id: sourceRow

            objectName: "sourceBadge"
            anchors.right: parent.right
            anchors.rightMargin: Theme.metrics.spaceXs
            anchors.verticalCenter: parent.verticalCenter
            spacing: Theme.metrics.spaceXs

            CpIcon {
                anchors.verticalCenter: parent.verticalCenter
                name: root.sourceIcon()
                size: 16
                tone: "secondary"
            }

            CpText {
                objectName: "sourceText"
                anchors.verticalCenter: parent.verticalCenter
                text: root.sourceText()
                typeStyle: "small"
                color: Theme.colors.textPrimary
            }
        }
    ]

    footer: [
        Row {
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            spacing: Theme.metrics.spaceXs

            CpIcon {
                anchors.verticalCenter: parent.verticalCenter
                name: root.modType === "pak" ? "type-pak" : "type-ue4ss"
                size: 16
                tone: "secondary"
            }

            CpText {
                objectName: "typeText"
                anchors.verticalCenter: parent.verticalCenter
                text: root.modType === "pak" ? qsTr("PAK") : (root.modType === "ue4ss-logic" ? qsTr("UE4SS Logic") : qsTr("UE4SS Script"))
                typeStyle: "caption"
                color: Theme.colors.textSecondary
            }
        },
        ToggleSwitch {
            id: toggle

            objectName: "cardToggle"
            anchors.right: parent.right
            anchors.rightMargin: -toggle.hitMargin
            anchors.verticalCenter: parent.verticalCenter
            enabled: root.valid && !Installed.busy
            focusPolicy: Qt.NoFocus
            checked: root.modEnabled
            Accessible.name: root.name
            onToggled: Installed.setEnabled(root.folderName, toggle.checked)

            // A click replaces the binding of "checked"; this keeps the switch in sync with
            // the model (for example after an invalid change was refused).
            Binding {
                target: toggle
                property: "checked"
                value: root.modEnabled
            }
        }
    ]
}
