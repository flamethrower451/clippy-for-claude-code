# Clippy for Claude Code

Microsoft's Office paperclip, back on your Windows desktop and acting out what [Claude Code](https://claude.com/claude-code) is doing. He reads when Claude reads, types when it types, and tells you when it needs you.

![Clippy's moves](All%20of%20Clippys%20moves.gif)

## What he does

- **Acts out Claude's work** across all your sessions. There is only ever one Clippy; they take turns.
- **Tells you when you're needed.** Badges on his corner count approvals (red `!`), questions (amber `?`) and finished tasks (green tick). Click one to go there.
- A pulsing green line marks the projects and chats Claude is working on. You can turn it off in Settings.
- **Shows what is left of your limits**: two small batteries for the 5-hour and weekly limits. Click them for reset times.
- **Chats.** Click him to read and continue your conversations, with permission questions shown in the window. Light or dark, in three sizes.
- **Keeps your projects tidy.** Icons for each project, the newest chat in green, A to Z or newest order, and a Completed area for chats you are done with. He can make a project out of a chat by finding the folder the app was built in, even when it covers several.
- **Keeps your ideas.** Write them down, then copy one, start a chat with it in any project, or make a new project from it.
- **Starts fresh cheaply.** He sums up long conversations in a README, on your PC, so a new one can carry on without re-reading everything.
- **Uploads a project to GitHub**, by having Claude prepare it and ask you before anything goes up.
- Puts headphones on when music plays, from Spotify, YouTube Music, browsers and most players. Add any other app in **Settings...**. He also wears a Santa hat in December.

Watching costs no usage: he only reads files Claude Code already keeps on your PC. Sending messages in his chat uses your Claude plan as normal.

| Light | Dark |
| --- | --- |
| ![The chat window, light](screenshots/chat-light.png) | ![The chat window, dark](screenshots/chat-dark.png) |

*The conversations in these pictures are made up.*

## Install

1. Download **[Clippy-Setup.exe](https://github.com/flamethrower451/clippy-for-claude-code/releases/latest/download/Clippy-Setup.exe)** (about 137 MB, mostly his animations).
2. Open it and press **Install**. Everything he needs is included, Python too, and it doesn't ask for administrator rights.
3. If Claude is open, close it and open it again.

Windows may say **"Windows protected your PC"**, because the setup isn't signed with a paid certificate. Press **More info**, then **Run anyway**. If you'd rather not, use the ZIP below: it's the same Clippy, and `installer/` holds the code the setup is made from.

You need 64-bit Windows 10 or 11, and Claude Code: the Claude desktop app's Code tab, or the command line version. Installed Claude Code after Clippy? Run the setup once more.

## What's in the download

- Clippy himself, with his original moves plus added ones: sipping coffee, typing, getting mail, dancing to music, hanging on when you drag him, and a Christmas set
- The chat window, the settings window and the setup
- His small Claude Code add-on, which is what makes the batteries and approval badges quick
- The scripts that built the added moves, if you want to make your own

## Install from the ZIP instead

This way needs [Python 3.12 or newer](https://www.python.org/downloads/) (tick **Add python.exe to PATH** when installing).

1. On this page, click **Code**, then **Download ZIP**, and unzip it somewhere he can stay.
2. Double-click **Install Clippy.bat**. It gets Pillow (the picture library he draws with), adds his small add-on to Claude Code, and starts him.

After that, he starts by himself with Claude Code, or from **Start Clippy.bat**. If you move his folder, run the installer again.

To send messages from his chat, click **Sign in** in it once. Claude Code handles the sign-in; Clippy never sees it.

## Using him

- **Click** to chat, **drag** to move him, **right-click** for the menu and **Settings...**
- In the chat, drag conversations onto a project, or right-click a project to start a new chat from its notes, hide older chats, rename it or upload it.
- Already built something in a chat? Right-click it and choose **Make a project from this chat...**. He works out which folder it is in and uses that folder as it is.
- A project can cover several folders, for work that spans more than one. Right-click it and open **Other folders it covers**.
- Right-click a chat to **open it in the Claude app**, or a project to open its newest chat there.
- **Hide chat** leaves only the project list. Double-click a chat to open it in the Claude app; new chats start there too.
- **Search** finds words in all your chats and marks the projects that have them. It keeps a small text copy on your PC to stay quick.
- With the chat hidden, **Stick to Claude** fixes the list to the side of the Claude window. They move, resize and minimise together, and you can drag both by the top of the list.
- The same **!**, **?** and tick badges as on Clippy's corner show beside projects and chats. Click one to go there.
- **Ideas** opens your notes (also in his right-click menu). They save as you type. **Use in a project...** starts a new chat with the idea typed in, and **New project...** makes a project from it. Nothing is sent until you send it.
- **Star** a project to keep it at the top. **Delete project...** moves its chats to the Recycle Bin and never touches its folder.
- The microphone button opens Windows' voice typing, which sends your voice to Microsoft. It isn't the Claude app's dictation and may not work as well, so check the text before sending.
- Give a project's bar a colour, so the important ones stand out: right-click it, **Colour**.
- **Sort** puts projects in A to Z or newest order. **Settings...** has bigger sizes for the text, and separate ones for the project icons.
- The newest chat in each project is green. Right-click a project to choose its icon; otherwise he uses the one in its folder, or a letter.
- **Completed**, at the bottom, holds chats you are done with. Drag them there or right-click them. It also follows a sidebar section called Completed, Finished, Done or Resolved in the Claude app.
- **Goodbye** in his menu sends him away until you start him again.

## Update

Right-click him, **Settings...**, **Check for updates**. He only looks when you press it, and keeps your settings, chats and notes. (Versions before 1.1.0 don't have the button: download the ZIP once more.)

## Remove

Used the setup? Remove **Clippy for Claude Code** in Windows' **Settings > Apps > Installed apps**. Your ideas, notes and settings stay unless you tick the box.

Used the ZIP? Run `python setup.py --remove` in his folder, choose **Goodbye** in his menu, then delete the folder.

## Privacy

He reads your Claude Code conversations from `~/.claude` and sends them nowhere. His settings (`clippy.json`), ideas (`ideas.json`), notes and chats stay on your PC and are left out of git. The READMEs he makes quote what you typed, so look before sharing a project's `notes` folder.

## How it fits together

| File | What it is |
| --- | --- |
| `clippy.pyw` | Clippy himself: watches sessions, picks moves, draws the balloon, badges and batteries |
| `chat.py` | The chat window |
| `built.py` | Works out which folder a chat's project is in |
| `ideas.py` | The ideas window |
| `icons.py` | The pictures beside projects |
| `notes.py` | Sums up conversations without using Claude |
| `music.py` | Notices when a music app is making sound; add yours to `PLAYERS` |
| `mod/` | The Claude Code add-on. It listens for "waiting", "finished" and limit readings, and adds nothing to requests |
| `search.py`, `dock.py` | Search, and sticking to the Claude window |
| `updater.py` | Gets a new version from GitHub when you ask |
| `installer/` | Makes `Clippy-Setup.exe`: run `python installer/build.py` |
| `make_animations.py`, `make_preview.py` | Build the added moves and the preview (these need numpy) |
| `art/`, `sheets/` | The original sprites, and the added ones |

## Licence

The code is under the [MIT licence](LICENSE): fork it, change it and share it. That does **not** cover the pictures (`art/`, `sheets/`, the icon and the preview), which are Microsoft's Clippy or built from him.

## Credits

`Clippy-Setup.exe` includes [Python](https://www.python.org/) and [Pillow](https://python-pillow.github.io/), each under its own licence, which is in his `python` folder.

**Clippy (Clippit) and his original artwork were created for Microsoft Office and belong to Microsoft.** The added moves here are built from that artwork. This is a free, unofficial fan project, not affiliated with, sponsored or endorsed by Microsoft or Anthropic. If you hold rights to anything here and want it taken down, please open an issue.
