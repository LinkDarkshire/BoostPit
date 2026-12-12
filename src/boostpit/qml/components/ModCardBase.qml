pragma ComponentBehavior: Bound
import QtQuick
import QtQuick.Controls.Basic
import BoostPit.Bridge 1.0

// Base of the mod cards (DESIGN 6.4, 6.5): preview with badges, title (max. 2 lines),
// subtitle, free "meta" and "footer" areas, speed-cut frame and the states ON/OFF, hover,
// selected and keyboard focus. InstalledModCard and BrowserCard fill the slots.
Control {
    id: root

    property string title: ""
    // e.g. "by Author - v1.2".
    property string subtitle: ""
    property url previewSource
    property string previewSeed: ""
    property string categoryIcon: "cat-other"
    // ON state: 2 px border in blue500.
    property bool active: false
    // OFF state dims the preview with a 45 % bgBase layer.
    property bool dimPreview: !root.active
    property bool selected: false
    // Hides the preview behind an opaque warning panel (sensitive content, FA-33).
    property bool concealPreview: false
    // Emitted when the user asks to uncover a concealed preview (click or "Show" button).
    signal revealRequested

    // Force hover and focus ring for galleries and tests.
    property bool forceHover: false
    property bool forceFocus: false
    // Surface behind the card (color of the speed-cut triangles).
    property color surfaceColor: Theme.colors.bgSurface

    // Slots (children are placed in the matching area).
    property alias badges: badgeRow.data
    property alias imageOverlay: overlayArea.data
    property alias meta: metaArea.data
    property alias footer: footerArea.data

    readonly property bool isHover: root.forceHover || root.hovered
    readonly property alias preview: preview
    readonly property real inset: 2

    implicitWidth: Theme.metrics.cardMinW
    implicitHeight: Theme.metrics.cardH
    padding: 0
    // Pooled delegates give their preview image back; reused ones request it again (T-112).
    GridView.onPooled: root.preview.pool()
    GridView.onReused: root.preview.reuse()
    ListView.onPooled: root.preview.pool()
    ListView.onReused: root.preview.reuse()
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus
    scale: root.isHover && !Theme.reducedMotion ? 1.02 : 1
    z: root.isHover || root.activeFocus ? 1 : 0

    Accessible.role: Accessible.ListItem
    Accessible.name: root.title

    Behavior on scale {
        enabled: !Theme.reducedMotion

        NumberAnimation {
            duration: Theme.metrics.fastMs
            easing.type: Easing.OutCubic
        }
    }

    background: Rectangle {
        radius: Theme.metrics.radiusS
        color: root.selected ? Theme.colors.bgSelected : (root.isHover ? Theme.colors.bgCardHover : Theme.colors.bgCard)

        Behavior on color {
            enabled: !Theme.reducedMotion

            ColorAnimation {
                duration: Theme.metrics.fastMs
            }
        }
    }

    PreviewImage {
        id: preview

        x: root.inset
        y: root.inset
        width: root.width - 2 * root.inset
        source: root.previewSource
        seed: root.previewSeed
        iconName: root.categoryIcon
    }

    // OFF dimming of the preview.
    Rectangle {
        objectName: "previewDim"
        x: preview.x
        y: preview.y
        width: preview.width
        height: preview.height
        color: Theme.colors.bgBase
        opacity: root.dimPreview ? 0.45 : 0

        Behavior on opacity {
            enabled: !Theme.reducedMotion

            NumberAnimation {
                duration: Theme.metrics.fastMs
            }
        }
    }

    // Opaque cover for sensitive previews: the content is not recognisable.
    Rectangle {
        objectName: "previewConceal"
        x: preview.x
        y: preview.y
        width: preview.width
        height: preview.height
        visible: root.concealPreview
        color: Theme.colors.bgCard

        Column {
            anchors.centerIn: parent
            spacing: Theme.metrics.spaceS

            CpIcon {
                anchors.horizontalCenter: parent.horizontalCenter
                name: "warning"
                size: 24
                tone: "secondary"
            }

            CpText {
                anchors.horizontalCenter: parent.horizontalCenter
                text: qsTr("Sensitive content")
                typeStyle: "small"
                color: Theme.colors.textSecondary
            }

            CpButton {
                objectName: "revealButton"
                anchors.horizontalCenter: parent.horizontalCenter
                text: qsTr("Show")
                variant: "accentOutline"
                Accessible.name: qsTr("Show preview of %1").arg(root.title)
                onClicked: root.revealRequested()
            }
        }

        MouseArea {
            objectName: "concealArea"
            anchors.fill: parent
            z: -1
            cursorShape: Qt.PointingHandCursor
            onClicked: root.revealRequested()
        }
    }

    Row {
        id: badgeRow

        x: preview.x + Theme.metrics.spaceS
        y: preview.y + Theme.metrics.spaceS
        spacing: Theme.metrics.spaceXs
    }

    Item {
        id: overlayArea

        x: preview.x + Theme.metrics.spaceS - Theme.metrics.spaceXs
        y: preview.y + preview.height - height - Theme.metrics.spaceS + Theme.metrics.spaceXs
        width: preview.width - 2 * Theme.metrics.spaceS
        height: Theme.metrics.chipH + 2 * Theme.metrics.spaceXs
    }

    CpText {
        id: titleText

        objectName: "cardTitle"
        x: Theme.metrics.spaceM
        y: preview.y + preview.height + Theme.metrics.spaceS
        width: root.width - 2 * Theme.metrics.spaceM
        height: Math.ceil(titleMetrics.height) * 2
        text: root.title
        typeStyle: "cardTitle"
        wrapMode: Text.Wrap
        maximumLineCount: 2
        elide: Text.ElideRight
        verticalAlignment: Text.AlignTop
    }

    TextMetrics {
        id: titleMetrics

        font.family: Theme.typeStyles.cardTitle.family
        font.pixelSize: Theme.typeStyles.cardTitle.pixelSize
        font.weight: Theme.typeStyles.cardTitle.weight
        text: "Ag"
    }

    CpText {
        id: subtitleText

        objectName: "cardSubtitle"
        x: Theme.metrics.spaceM
        y: titleText.y + titleText.height + Theme.metrics.spaceXs
        width: root.width - 2 * Theme.metrics.spaceM
        text: root.subtitle
        typeStyle: "small"
        color: Theme.colors.textSecondary
        elide: Text.ElideRight
    }

    Item {
        id: metaArea

        x: Theme.metrics.spaceM
        y: subtitleText.y + subtitleText.height + Theme.metrics.spaceXs
        width: root.width - 2 * Theme.metrics.spaceM
        height: footerArea.y - y
    }

    Item {
        id: footerArea

        objectName: "cardFooter"
        x: Theme.metrics.spaceM
        width: root.width - 2 * Theme.metrics.spaceM
        height: Theme.metrics.rowH
        y: root.height - height - Theme.metrics.spaceS
    }

    SpeedCutFrame {
        objectName: "cardFrame"
        anchors.fill: parent
        z: 10
        surfaceColor: root.surfaceColor
        borderColor: root.active ? Theme.colors.blue500 : Theme.colors.borderSubtle
        borderWidth: root.active ? Theme.metrics.borderPx + 1 : Theme.metrics.borderPx
        focusRing: root.visualFocus || root.forceFocus
    }
}
