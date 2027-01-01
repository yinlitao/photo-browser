# Photo Browser

Browse folders of photos and videos on a Mac: small pictures by month, one picture at a time with the arrow keys, video, and details such as camera and location. Your photos stay on your computer, and the app never changes or deletes them.

## Install

Open **Terminal** (press Cmd+Space, type Terminal, press Return), paste this line and press Return:

```
curl -fsSL https://raw.githubusercontent.com/yinlitao/photo-browser/main/install.sh | bash
```

Then double-click **Photo Browser** on your Desktop. It finds the shared `Flickr` and `Photo Comments` folders in your iCloud Drive by itself, so accept those invitations first. To use a different folder, open **Settings**, then **Owner settings**. If your Mac asks to allow access to the folder, click **Allow**.

## Updates

New versions install by themselves each time you start the app. Your version number is at the bottom left. To check now, click **Settings**, then **Check for updates**.

The current version is in [version.json](version.json).

## Sharing a folder

If you own a folder that you share through iCloud, tick **I share this folder** in **Settings**, under **Owner settings**. The app keeps small pictures in a hidden folder inside it, so the people you share with can look through everything without downloading the full photos. A full photo downloads only when it is opened.

## Ratings and comments

The owner makes one folder in iCloud Drive called `Photo Comments` and shares it with **Can make changes**. Everyone accepts the invitation. Names come from each Mac and can be changed in **Settings**. Ratings are 1 to 5 stars; 0 means not rated. Each person's ratings and comments are kept in their own small file in that folder. The photos are never changed.

## Remove

Delete `Photo Browser.command` from your Desktop and the folder `~/Library/Application Support/Photo Browser`. Your photos are not affected.

## Publish a change (owner)

1. Raise `VERSION` in `photo_browser.py`.
2. Run `./make-release.sh "What changed"`.
3. Commit and push to `main`.
