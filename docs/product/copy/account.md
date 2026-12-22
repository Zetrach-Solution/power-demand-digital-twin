# Copy: signing in and out

Product manager, 2026-10-22, for the Product Engineer's login in the grid workbench (`web/`). Identity is the
gateway's (decision 0033: invitation-only accounts, OIDC sign-in). The term pair "sign in / sign out" and its
Japanese pair are in `docs/GLOSSARY.md` first.

**Rules the text follows.**
- `{account}` is the name the identity provider returns for the signed-in account, or its email when there is no
  name. The build or the page fills it; no copy file holds an account's name or address.
- One pair of words everywhere: "sign in" and "sign out" in English, and the glossary's pair in Japanese. Never
  "log in", or "login" as a verb, and never the other Japanese rendering the glossary row rules out.
- A failure message says what happened and what to do, and nothing about why the identity provider refused. It never
  says whether an account exists. "Sign-in failed" is for a returning redirect that carries an error or cannot be
  finished; "Sign-in unreachable" is for the identity provider not answering when the page sends the person to it.
- The no-access page (an HTTP 403 for a signed-in account) says only that this account cannot open the page. It never
  names what the page holds, which accounts can open it, or why, so it reveals nothing about the page or other
  accounts.
- The not-signed-in page is shown only for the moment before the redirect. Its link is the fallback when the redirect
  does not happen.

## Header

| Key | EN |
|---|---|
| Header, signed in | Signed in as {account} |
| Header, sign out | Sign out |
| Header, sign in again | Sign in again |

JA UI copy:

```text
| Header, signed in | {account}でログイン中 |
| Header, sign out | ログアウト |
| Header, sign in again | もう一度ログイン |
```

## Failure and expiry

| Key | EN |
|---|---|
| Sign-in failed | Sign-in did not succeed. Try again, or contact the person who invited you. |
| Sign-in unreachable | The sign-in page could not be reached. Try again in a few minutes, or contact the person who invited you. |
| Session expired | Your session has expired. Sign in again to continue. |
| Signed out | You have signed out. |

JA UI copy:

```text
| Sign-in failed | ログインできませんでした。もう一度お試しいただくか、招待した担当者にお問い合わせください。 |
| Sign-in unreachable | ログインのページに接続できませんでした。しばらくしてからもう一度お試しいただくか、招待した担当者にお問い合わせください。 |
| Session expired | ログインの有効期限が切れました。続けるには、もう一度ログインしてください。 |
| Signed out | ログアウトしました。 |
```

## Not signed in

| Key | EN |
|---|---|
| Not signed in, heading | Sign in to continue |
| Not signed in, text | These pages are for invited accounts only. Taking you to the sign-in page. |
| Not signed in, link | Go to the sign-in page |

JA UI copy:

```text
| Not signed in, heading | ログインしてください |
| Not signed in, text | このサイトは招待されたアカウント専用です。ログインのページに移動します。 |
| Not signed in, link | ログインのページへ進む |
```

## No access

| Key | EN |
|---|---|
| No access, heading | You do not have access to this page |
| No access, text | Your account cannot open this page. If you think it should, contact the person who invited you. |
| No access, link | Back to the Overview |

JA UI copy:

```text
| No access, heading | このページを表示する権限がありません |
| No access, text | このアカウントでは、このページを開けません。開けるはずの場合は、招待した担当者にお問い合わせください。 |
| No access, link | 概要に戻る |
```
