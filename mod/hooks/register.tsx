// chat-pictures. Claude calls show_image with a PNG. The mod copies it once into a
// folder that a sync tool (Syncthing, for one) mirrors to the Mac, as <id>.png, and
// draws, under the call, a caption line and a box sized to the picture, filled with
// kitty image placeholders: one per cell, its row and column as diacritics, the
// picture's number as the colour. Each box row ends in an invisible tag. The script
// mac/chat_pictures.py, running in iTerm2 on the Mac, reads the tags and sends iTerm2
// the picture once; iTerm2 then draws it in the placeholder cells wherever they
// scroll. Nothing but text goes through mosh.
//
// Claude Code's Text refuses the placeholder character itself (U+10EEEE, private
// use), so the cells hold a stand-in, a space carrying U+E01EF, which
// host/placeholders.py swaps for U+10EEEE in Claude Code's output. Run Claude Code
// through it (see run.sh).
import type { Register } from 'claude-code'

const TOOL = 'show_image'
// A terminal cell is about this much wider than tall (an iTerm2 cell is often about 18 x 42 px).
const CELL_RATIO = 0.43
const MAX_COLUMNS = 100
const MAX_ROWS = 30 // both under 128, the diacritics below

type Shown = { id: string; name: string; width: number; height: number }

// What each call showed, by tool_use_id, for drawing its row.
const shown = new Map<string, Shown>()

// The tag after each box row: two blank cells carrying invisible marks (Variation
// Selector Supplement characters, U+E0100 on: no width, nothing drawn). The first
// carries the picture id, one mark per hex digit; the second the row's number, the
// box's rows and its columns. Two cells, as a cell keeps at most 8 marks through mosh.
const mark = (n: number) => String.fromCodePoint(0xe0100 + n)
export function rowTag(id: string, row: number, box: { columns: number; rows: number }): string {
  return ' ' + [...id].map(c => mark(parseInt(c, 16))).join('') + ' ' + mark(row) + mark(box.rows) + mark(box.columns)
}

// kitty's row and column diacritics (gen/rowcolumn-diacritics.txt), the first 128:
// rows and columns stay below MAX_ROWS and MAX_COLUMNS.
const DIACRITICS = [..."\u{305}\u{30d}\u{30e}\u{310}\u{312}\u{33d}\u{33e}\u{33f}\u{346}\u{34a}\u{34b}\u{34c}\u{350}\u{351}\u{352}\u{357}\u{35b}\u{363}\u{364}\u{365}\u{366}\u{367}\u{368}\u{369}\u{36a}\u{36b}\u{36c}\u{36d}\u{36e}\u{36f}\u{483}\u{484}\u{485}\u{486}\u{487}\u{592}\u{593}\u{594}\u{595}\u{597}\u{598}\u{599}\u{59c}\u{59d}\u{59e}\u{59f}\u{5a0}\u{5a1}\u{5a8}\u{5a9}\u{5ab}\u{5ac}\u{5af}\u{5c4}\u{610}\u{611}\u{612}\u{613}\u{614}\u{615}\u{616}\u{617}\u{657}\u{658}\u{659}\u{65a}\u{65b}\u{65d}\u{65e}\u{6d6}\u{6d7}\u{6d8}\u{6d9}\u{6da}\u{6db}\u{6dc}\u{6df}\u{6e0}\u{6e1}\u{6e2}\u{6e4}\u{6e7}\u{6e8}\u{6eb}\u{6ec}\u{730}\u{732}\u{733}\u{735}\u{736}\u{73a}\u{73d}\u{73f}\u{740}\u{741}\u{743}\u{745}\u{747}\u{749}\u{74a}\u{7eb}\u{7ec}\u{7ed}\u{7ee}\u{7ef}\u{7f0}\u{7f1}\u{7f3}\u{816}\u{817}\u{818}\u{819}\u{81b}\u{81c}\u{81d}\u{81e}\u{81f}\u{820}\u{821}\u{822}\u{823}\u{825}\u{826}\u{827}\u{829}\u{82a}\u{82b}\u{82c}"]
const STAND_IN = ' \u{E01EF}'

// The kitty image number the colour carries: the id's first 24 bits, never 0.
export function imageNumber(id: string): number {
  return parseInt(id.slice(0, 6), 16) || 1
}

// One box row: a placeholder per cell. Only the first carries its row and column; kitty
// gives a bare placeholder the row of the one to its left and the next column. So the
// rest of every row is the same text, which mosh needn't resend when the chat scrolls.
export function placeholderRow(row: number, columns: number): string {
  return STAND_IN + DIACRITICS[row]! + DIACRITICS[0]! + STAND_IN.repeat(columns - 1)
}

// The engine has Uint8Array.fromBase64; the type library this mod is checked with doesn't.
const fromBase64 = (text: string) => (Uint8Array as unknown as { fromBase64(s: string): Uint8Array }).fromBase64(text)

function pngSize(bytes: Uint8Array): { width: number; height: number } | null {
  const signature = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]
  if (bytes.length < 24 || signature.some((b, i) => bytes[i] !== b)) return null
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength)
  return { width: view.getUint32(16), height: view.getUint32(20) }
}

// The picture a result names: `...: <name> (<w>x<h>), pic <id>.`
function fromResult(output: unknown): Shown | undefined {
  const text = typeof output === 'string' ? output : Array.isArray(output) ? output.map(b => (b as { text?: string }).text ?? '').join('') : ''
  const m = /: (.+) \((\d+)x(\d+)\), pic ([0-9a-f]{8})\./.exec(text)

  return m ? { name: m[1]!, width: Number(m[2]), height: Number(m[3]), id: m[4]! } : undefined
}

// The box in cells: as wide as fits, as tall as the picture's shape needs.
export function boxOf(width: number, height: number, room: number): { columns: number; rows: number } {
  let columns = Math.max(10, Math.min(MAX_COLUMNS, room))
  let rows = Math.round((columns * height * CELL_RATIO) / width)
  if (rows > MAX_ROWS) {
    rows = MAX_ROWS
    columns = Math.max(10, Math.round((rows * width) / (height * CELL_RATIO)))
  }
  return { columns, rows: Math.max(2, rows) }
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const started = await next(e)
    await $.tool.register({
      name: TOOL,
      description:
        'Shows a PNG picture to the person, inline in the chat at full resolution. Use it whenever the person should see an image: a screenshot you took, a diagram, a design, a picture they asked for. Input: the path of a .png file.',
      inputSchema: {
        type: 'object',
        properties: { path: { type: 'string', description: 'Path of a .png file, absolute or relative to the working directory' } },
        required: ['path'],
      },
      isDeferred: false,
    })

    return started
  })

  on('tool.run', { tool: 'mcp__chat-pictures__show_image' }, async ($, e) => {
    const path = String((e as { path?: unknown }).path ?? '')
    if (!/\.png$/i.test(path)) return { deny: 'chat-pictures: only .png files can be shown.' }
    const head = await $.fs.read(path, { as: 'bytes', offset: 0, length: 24 }).catch(() => null)
    const size = head ? pngSize(fromBase64(head.base64)) : null
    if (!size) return { deny: `chat-pictures: ${path} is not a PNG that can be read.` }
    const id = crypto.randomUUID().slice(0, 8)
    // The folder synced to the Mac: CHAT_PICTURES_DIR, else the first line of
    // ~/.config/chat-pictures/folder, else ~/claude-pictures. A leading ~ is the home folder.
    const home = (await $.env.get('HOME')) ?? ''
    const configured =
      (await $.env.get('CHAT_PICTURES_DIR')) ||
      (await $.fs.read(`${home}/.config/chat-pictures/folder`).then(text => String(text).split('\n')[0]!.trim(), () => ''))
    const folder = (configured || '~/claude-pictures').replace(/^~(?=\/|$)/, home)
    await $.fs.copy(path, `${folder}/${id}.png`)
    const name = path.split('/').pop() ?? path
    shown.set(e.tool_use_id ?? '', { id, name, ...size })

    // A plugin's tool answers text; the row is drawn from it again after a resume.
    return { result: `Shown to the person in the chat: ${name} (${size.width}x${size.height}), pic ${id}.` }
  }).catch(() => ({ deny: 'chat-pictures: the picture could not be shown.' }))

  on('ui.render', { component: 'ToolResult' }, ($, e, next) => {
    const props = e.props as { tool: string; output: unknown; isErrored: boolean }
    if (!props.tool.endsWith(TOOL) || props.isErrored) return next(e)
    const pic = shown.get(e.requestId) ?? fromResult(props.output)
    if (!pic) return next(e)
    const { Box, Text } = $.ui.resolve(e)
    const box = boxOf(pic.width, pic.height, (e.viewport?.columns ?? 100) - 10)

    // The painter finds the pictures by their tags; it reads the caption only to say in
    // its log what it saw when the tags don't come through.
    const colour = '#' + imageNumber(pic.id).toString(16).padStart(6, '0')
    return (
      <Box flexDirection="column">
        <Text dimColor>{`[pic ${pic.id} ${box.columns}x${box.rows}] ${pic.name}`}</Text>
        {Array.from({ length: box.rows }, (_, row) => (
          <Box key={String(row)} flexDirection="row">
            <Text color={colour}>{placeholderRow(row, box.columns)}</Text>
            <Text>{rowTag(pic.id, row, box)}</Text>
          </Box>
        ))}
      </Box>
    )
  })
}
