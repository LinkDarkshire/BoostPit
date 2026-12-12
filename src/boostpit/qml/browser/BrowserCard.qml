pragma ComponentBehavior: Bound
import QtQuick
import BoostPit.Bridge 1.0
import "../components"

// Mod card of the Browse page (DESIGN 6.5), based on ModCardBase. All texts come from the API
// and are shown as plain text (CpText default).
ModCardBase {
    id: root

    required property string source
    required property string itemType
    required property var itemId
    required property string name
    required property string submitter
    required property string version
    required property real likeCount
    required property real viewCount
    required property string thumbnailUrl
    required property string categoryName
    required property string profileUrl
    required property bool sensitive
    required property var contentRatings

    // FA-33: uncovered by the user, for this card and this session only.
    property bool revealed: false
    // Text of the warning, shown on every sensitive card also when the blur is off.
    readonly property string warningText: root.contentRatings.length > 0 ? qsTr("Sensitive: %1").arg(root.contentRatings.join(", ")) : qsTr("Sensitive content")

    signal openRequested(string url)

    // Counts may exceed 32 bit; show them as whole numbers.
    function formatCount(value: real): string {
        return Number(value).toLocaleString(Qt.locale(), "f", 0);
    }

    title: root.name
    subtitle: root.version !== "" ? qsTr("by %1 - v%2").arg(root.submitter).arg(root.version) : qsTr("by %1").arg(root.submitter)
    previewSource: App.previewUrl(root.thumbnailUrl)
    previewSeed: root.itemType + ":" + root.itemId
    categoryIcon: Theme.categoryIcon(root.categoryName)
    implicitHeight: Theme.metrics.browserCardH
    dimPreview: false
    concealPreview: root.sensitive && Settings.blurSensitive && !root.revealed
    onRevealRequested: root.revealed = true
    // A recycled delegate shows another entry: it starts covered again.
    onSourceChanged: root.revealed = false
    onItemIdChanged: root.revealed = false
    onItemTypeChanged: root.revealed = false

    imageOverlay: [
        Rectangle {
            objectName: "sensitiveWarning"
            visible: root.sensitive
            x: Theme.metrics.spaceXs
            anchors.verticalCenter: parent.verticalCenter
            width: Math.min(warningRow.implicitWidth + 2 * Theme.metrics.spaceS, parent.width - 2 * Theme.metrics.spaceXs)
            height: Theme.metrics.chipH - Theme.metrics.spaceS
            radius: Theme.metrics.radiusS
            color: Theme.colors.imageScrim
            clip: true
            Accessible.role: Accessible.StaticText
            Accessible.name: root.warningText

            Row {
                id: warningRow

                anchors.verticalCenter: parent.verticalCenter
                x: Theme.metrics.spaceS
                spacing: Theme.metrics.spaceXs

                CpIcon {
                    anchors.verticalCenter: parent.verticalCenter
                    name: "warning"
                    size: 14
                    tone: "secondary"
                }
                CpText {
                    objectName: "sensitiveWarningText"
                    anchors.verticalCenter: parent.verticalCenter
                    width: Math.min(implicitWidth, root.width - 6 * Theme.metrics.spaceM)
                    text: root.warningText
                    typeStyle: "caption"
                    elide: Text.ElideRight
                }
            }
        }
    ]

    meta: [
        Row {
            spacing: Theme.metrics.spaceM

            Row {
                spacing: Theme.metrics.spaceXs

                CpIcon {
                    name: "like"
                    size: 16
                    tone: "secondary"
                }
                CpText {
                    text: root.formatCount(root.likeCount)
                    typeStyle: "small"
                    color: Theme.colors.textSecondary
                }
            }

            Row {
                spacing: Theme.metrics.spaceXs

                CpIcon {
                    name: "eye"
                    size: 16
                    tone: "secondary"
                }
                CpText {
                    text: root.formatCount(root.viewCount)
                    typeStyle: "small"
                    color: Theme.colors.textSecondary
                }
            }
        }
    ]

    footer: [
        CpButton {
            objectName: "openButton"
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            text: qsTr("Open")
            variant: "accentOutline"
            iconName: "external-link"
            Accessible.name: qsTr("Open %1 on GameBanana").arg(root.name)
            onClicked: root.openRequested(root.profileUrl)
        }
    ]
}
