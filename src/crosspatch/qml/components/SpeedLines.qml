pragma ComponentBehavior: Bound
import QtQuick
import CrossPatch.Bridge 1.0

// Deterministic speed lines (DESIGN 4): 3-6 parallel streaks at the slant angle,
// 2 px wide, 40-160 px long, fading out. The pattern depends only on "seed".
Item {
    id: root

    // Seed string; the same seed always yields the same pattern.
    property string seed: ""
    // Number of lines; 0 derives 3..6 from the seed.
    property int count: 0
    property color color: Theme.colors.cyan400
    property real minAlpha: 0.15
    property real maxAlpha: 0.45
    // Slow ambient drift (8 s loop); never runs with reduced motion or an inactive window.
    property bool animated: false
    // Drift position 0..1.
    property real drift: 0
    // The generated line descriptions {x, y, length, alpha}; x and y are fractions.
    readonly property var lines: root.buildLines(root.seed, root.count, root.minAlpha, root.maxAlpha)

    function makeRandom(seed: string): var {
        let h = 1779033703 ^ seed.length;
        for (let i = 0; i < seed.length; i++) {
            h = Math.imul(h ^ seed.charCodeAt(i), 3432918353);
            h = (h << 13) | (h >>> 19);
        }
        let a = h >>> 0;
        return () => {
            a = (a + 0x6D2B79F5) >>> 0;
            let t = a;
            t = Math.imul(t ^ (t >>> 15), t | 1);
            t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
            return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
        };
    }

    function buildLines(seed: string, count: int, minAlpha: real, maxAlpha: real): var {
        const next = root.makeRandom(seed);
        const n = count > 0 ? count : 3 + Math.floor(next() * 4);
        const result = [];
        for (let i = 0; i < n; i++) {
            result.push({
                x: next(),
                y: (i + 0.5 + (next() - 0.5) * 0.6) / n,
                length: 40 + Math.round(next() * 120),
                alpha: minAlpha + next() * (maxAlpha - minAlpha)
            });
        }
        return result;
    }

    clip: true
    Accessible.ignored: true

    Repeater {
        model: root.lines

        Rectangle {
            id: line

            required property var modelData

            readonly property real span: root.width + line.width

            width: line.modelData.length
            height: 2
            rotation: -Theme.metrics.slantDeg
            x: ((line.modelData.x + root.drift) % 1) * line.span - line.width
            y: line.modelData.y * root.height

            gradient: Gradient {
                orientation: Gradient.Horizontal

                GradientStop {
                    position: 0
                    color: Qt.alpha(root.color, line.modelData.alpha)
                }
                GradientStop {
                    position: 1
                    color: Qt.alpha(root.color, 0)
                }
            }
        }
    }

    NumberAnimation on drift {
        running: root.animated && !Theme.reducedMotion && root.visible && Qt.application.state === Qt.ApplicationActive
        from: 0
        to: 1
        duration: Theme.metrics.ambientMs
        loops: Animation.Infinite
    }
}
