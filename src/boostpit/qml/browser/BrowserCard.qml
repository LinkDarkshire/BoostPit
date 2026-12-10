pragma ComponentBehavior: Bound
import QtQuick
import BoostPit.Bridge 1.0
import "../components"

// Mod card of the Browse page (DESIGN 6.5), based on ModCardBase. All texts come from the API
// and are shown as plain text (CpText default).
ModCardBase {
    id: root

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
    concealPreview: root.sensitive && Settings.blurSensitive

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
