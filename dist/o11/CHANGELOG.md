# Changelog

## [0.3.0](https://github.com/ZenRows/zenrows-integrations/compare/o11-v0.2.0...o11-v0.3.0) (2026-12-18)


### Features

* **client-header:** Monid and o11 send X-ZenRows-Client, and every code host must name itself ([#42](https://github.com/ZenRows/zenrows-integrations/issues/42)) ([d448257](https://github.com/ZenRows/zenrows-integrations/commit/d4482578b7b8edd7e91a7d0d5ef88be85f98717c))
* **fetch:** Fetch Page promised Extract options it does not accept ([#54](https://github.com/ZenRows/zenrows-integrations/issues/54)) ([479e9f0](https://github.com/ZenRows/zenrows-integrations/commit/479e9f092d7f6972e1ebddd972d57702983ff267))
* **o11:** charge Fetch and Extract from the credits field (include=credits) ([#46](https://github.com/ZenRows/zenrows-integrations/issues/46)) ([492fa05](https://github.com/ZenRows/zenrows-integrations/commit/492fa05572c420b99bd412884de6b68284ae5a79))

## [0.2.0](https://github.com/ZenRows/zenrows-integrations/compare/o11-v0.1.0...o11-v0.2.0) (2026-12-09)


### Features

* **batch:** a List Batch Jobs action lists the batch jobs on your account, newest first, with each job's latest run ([01a1bbb](https://github.com/ZenRows/zenrows-integrations/commit/01a1bbba8b0480047123b964cdaa2aece8dd0147))


### Bug Fixes

* **batch:** the batch actions say they fetch pages, the same word the Fetch action uses ([01a1bbb](https://github.com/ZenRows/zenrows-integrations/commit/01a1bbba8b0480047123b964cdaa2aece8dd0147))

## 0.1.0 (2026-12-03)


### Features

* list Zenrows on o11.ai, generated from the API spec ([#25](https://github.com/ZenRows/zenrows-integrations/issues/25)) ([f9b1b6d](https://github.com/ZenRows/zenrows-integrations/commit/f9b1b6d27b8d6aced9c60e402428ffac0c2d95a1))


### Bug Fixes

* The Fetch and Extract price terms say that a request Zenrows could not carry out uses no credits, but a 404 or 410 from the target counts as carried out and is charged. ([30fbfea](https://github.com/ZenRows/zenrows-integrations/commit/30fbfeac2b3876a568634f846f4369787028dcfd))
