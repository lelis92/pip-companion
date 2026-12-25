// Gives chats from the Pip app Pip's own face in the Hermes desktop sidebar.
// Styling only: it paints over the generic glyph of badges the app itself labels "pip".
const FACE = 'M4.6 3h2.8a1.6 1.6 0 0 1 1.6 1.6v6.3a1.6 1.6 0 0 1-1.6 1.6H4.6A1.6 1.6 0 0 1 3 10.9V4.6A1.6 1.6 0 0 1 4.6 3zM16.6 3h2.8A1.6 1.6 0 0 1 21 4.6v6.3a1.6 1.6 0 0 1-1.6 1.6h-2.8a1.6 1.6 0 0 1-1.6-1.6V4.6A1.6 1.6 0 0 1 16.6 3zM5.2 15h3v3h-3zM7.4 17.6h9.2v3H7.4zM15.8 15h3v3h-3z'
const MASK = `url("data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="2 1.8 20 20"><path d="${FACE}"/></svg>`)}")`
const BADGE = '[data-slot="session-source-badge"][data-messaging-source="pip"]'
const CSS = `
${BADGE} > svg { background: currentColor; -webkit-mask: ${MASK} center / contain no-repeat; mask: ${MASK} center / contain no-repeat; }
${BADGE} > svg > * { display: none; }
`

export default {
  id: 'pip-face',
  name: 'Pip face',
  description: "Shows Pip's face on chats from the Pip app.",
  register(ctx) {
    const style = document.createElement('style')
    style.textContent = CSS
    document.head.append(style)
    ctx.onDispose(() => style.remove())
  }
}
