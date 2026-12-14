# Security

PF PrintFloor can pause and stop prints and switch printers off through their smart plugs, so security problems
matter here even though it runs on a home network.

## Reporting a problem

Please **don't open a public issue** for a security problem. Report it privately instead:
[Report a vulnerability](https://github.com/pomeroyfamily/pf-printfloor/security/advisories/new)
(GitHub's private reporting; only the maintainer sees it).

Include what you found, how to reproduce it, and which version you're on (Settings → About). You'll get a reply
as soon as possible, usually within a few days. This is a free, part-time project, so there's no bounty.

## What's in scope

- The dashboard itself: the web app, its API, the AI connector (`/mcp`), and the Docker image.
- How it stores and uses secrets (Bambu access codes and account token, Govee key, notification addresses).

Not in scope: the printers' own firmware or cloud services, and setups that put the dashboard on the internet
without a sign-in in front of it (the README says not to; see
[Remote access and security](README.md#remote-access-and-security)).

## Supported versions

Only the newest release gets fixes. Update with `docker compose pull && docker compose up -d`.
