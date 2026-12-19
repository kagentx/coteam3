"""What its owner is told when no window of the Mac app is there to tell them: the small agent program that runs
in the background (run.py --notify) says it with the system's own notifications.

The words are the Mac app's (desktop-app/src/watch.js), so that a person is told the same whichever of the two
runs. Clicking such a notification cannot open the page in a browser (the system gives a script no way to), so
what it says ends with where to look."""
import subprocess
import sys

from . import lang

WHERE = lang.N_('，在网页上打开 Co Team 3 查看')


def words(event):
    """(title, body) for one event of App._notice, or None for one that is not told. In the language its owner reads
    the app in (the core whose badge was asked for says it: App.badge)."""
    kind, who, where = event.get('kind'), event.get('who') or lang.t('同事'), lang.t(WHERE)
    if kind == 'draft':
        unsure = int(event.get('unsure') or 0)
        return lang.t('{who} 问了你一个问题', who=who), (lang.t('草稿已写好，有 {n} 处拿不准，等你确认', n=unsure) if unsure > 0 else lang.t('草稿已写好，等你确认')) + where
    if kind == 'manual':
        return lang.t('{who} 问了你一个问题', who=who), lang.t('这次没有写出草稿，要你自己回答') + where
    if kind == 'answer':
        how = event.get('answer')
        if how == 'declined':
            return lang.t('{who} 没有回答你的问题', who=who), lang.t('看看原因') + where
        if how == 'talk':
            return lang.t('{who} 想和你当面聊', who=who), lang.t('你问的问题改成当面聊')
        if how == 'auto':
            return lang.t('{who} 的 Agent 回答了你', who=who), lang.t('本人没看过##{who}', who=who) + where
        return lang.t('{who} 回答了你', who=who), lang.t('看看回答') + where
    if kind == 'auto':
        return lang.t('已自动回答 {who}', who=who), lang.t('没有经过你确认') + where
    return None


def post(title, body, run=subprocess.run):
    """Show one notification. The words go to the script as its arguments, never into its text: nothing in a
    colleague's name can become a command. -> was it shown."""
    if sys.platform != 'darwin':
        return False
    script = ['-e', 'on run argv', '-e', 'display notification (item 2 of argv) with title (item 1 of argv)', '-e', 'end run']
    try:
        run(['/usr/bin/osascript'] + script + [title, body], timeout=10, check=True, capture_output=True)
        return True
    except (OSError, subprocess.SubprocessError):
        return False
