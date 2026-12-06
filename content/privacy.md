+++
title = "Privacy"
description = "What oss.bowerbird.si records when you visit: self-hosted Rybbit analytics, what it collects, how long it is kept, and what it never does."
+++

This site counts visits so we can see which packages and pages people use. It does that with [Rybbit](https://github.com/rybbit-io/rybbit), an open-source analytics tool that we host ourselves at `analytics.gingermedia.biz`. Nothing goes to an advertising network or a third-party analytics service.

## What Rybbit records

- **Pages you view:** the page's address and title, and the page that linked you here (the referrer). Query strings in addresses are not recorded.
- **Links you follow to other sites:** the link's address and its text.
- **Approximate location:** worked out from your IP address. The IP address itself is not stored.
- **Browser and device:** the browser, operating system, device type and screen size.
- **A visitor ID:** a random identifier kept in your browser's local storage, so that several visits count as one visitor. It contains nothing about you, and you can remove it by clearing this site's data in your browser.

Visit records are deleted after 90 days. The statistics are private: there is no public dashboard, and we don't sell or share them.

## What this site never does

- No advertising, no ad networks and no tracking across other websites.
- No accounts, forms or newsletters: the site never asks for your name or email address.
- Search runs entirely in your browser. What you type in the search box is not sent anywhere.

## Other things stored in your browser

If you switch between the light and dark theme, your choice is kept in local storage so the next page uses it. Nothing else is stored.

## If you block analytics

Every page works the same with the analytics script blocked, for example by a content blocker. Nothing on the site depends on it.

## Hosting

Cloudflare Pages delivers this site. Like any web host, Cloudflare processes each request, including your IP address, to serve the page and to protect the site against abuse.

## Questions

Open an issue in the site's [GitHub repository](https://github.com/bowerbird-si/docs/issues).
