// Two local enhancements. The page reads and works without this file.
;(() => {
  'use strict'

  const button = document.getElementById('copy-command')
  const command = document.getElementById('install-command')
  const status = document.getElementById('copy-status')

  // Used when the Clipboard API is missing or refuses, for example on a page
  // served over plain HTTP from another host. Leaves the command selected so it
  // can still be copied by hand.
  const copyBySelection = () => {
    const range = document.createRange()
    range.selectNodeContents(command)
    const selection = window.getSelection()
    selection.removeAllRanges()
    selection.addRange(range)
    try {
      return document.execCommand('copy')
    } catch {
      return false
    }
  }

  button.hidden = false
  button.addEventListener('click', async () => {
    status.textContent = ''
    let copied = false
    try {
      await navigator.clipboard.writeText(command.textContent)
      copied = true
    } catch {
      copied = copyBySelection()
      button.focus()
    }
    status.textContent = copied
      ? 'Command copied.'
      : 'Copy did not work. The command is selected, so copy it with your keyboard.'
  })

  // A missing or unplayable recording is reported on the <source> element.
  const video = document.getElementById('demo-video')
  const source = document.getElementById('demo-source')
  const missing = document.getElementById('video-missing')
  const player = document.getElementById('player')
  const showMissing = () => {
    missing.hidden = false
    player.hidden = true
  }
  source.addEventListener('error', showMissing)
  video.addEventListener('error', showMissing)
  // The failure can happen before this deferred script runs. The same state also
  // appears briefly while a good source is still being chosen, so load again and
  // let the error listener decide.
  if (video.networkState === HTMLMediaElement.NETWORK_NO_SOURCE) video.load()
})()
