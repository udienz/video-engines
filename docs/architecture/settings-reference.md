# Settings Reference

Generated from `DEFINITIONS` in `ve_orchestrator/app_settings.py` by `scripts/gen_settings_doc.py`; do not edit by hand. The dashboard Settings page edits these keys; clearing one returns it to its environment value.

## Batas waktu

| Key | Kind | Default | Accepted | Meaning |
|---|---|---|---|---|
| `exec.timeout.echo` | integer | - | whole seconds, more than 0 | Execution time limit of echo tasks (seconds) |
| `exec.timeout.ffmpeg` | integer | - | whole seconds, more than 0 | Execution time limit of ffmpeg tasks (seconds) |
| `exec.timeout.publishing` | integer | - | whole seconds, more than 0 | Execution time limit of publishing tasks (seconds) |
| `exec.timeout.qc` | integer | - | whole seconds, more than 0 | Execution time limit of qc tasks (seconds) |
| `exec.timeout.render` | integer | - | whole seconds, more than 0 | Execution time limit of render tasks (seconds) |
| `exec.timeout.tts` | integer | - | whole seconds, more than 0 | Execution time limit of tts tasks (seconds) |

## Eksekusi

| Key | Kind | Default | Accepted | Meaning |
|---|---|---|---|---|
| `exec.aging_cap` | number | - | a number | Most priority a wait can add |
| `exec.aging_per_minute` | number | - | a number | Priority gained per minute of waiting |
| `exec.backoff_base_seconds` | number | - | a number | First wait before a retry (seconds) |
| `exec.backoff_cap_seconds` | number | - | a number | Longest wait before a retry (seconds) |
| `exec.backoff_factor` | number | - | a number | Growth of the wait between retries |
| `exec.backoff_jitter` | number | - | a number | Random share added to the wait (0 to 1) |
| `exec.cancel_grace_seconds` | number | - | a number | Time a worker gets to stop after a cancel (seconds) |
| `exec.dispatch_batch` | integer | - | a number | Tasks placed per pass |
| `exec.heartbeat_interval_seconds` | number | - | a number | Heartbeat interval of a worker (seconds) |
| `exec.lease_grace_seconds` | number | - | a number | Grace after a lease expires (seconds) |
| `exec.lease_seconds` | number | - | a number | Lease of a running task (seconds) |
| `exec.max_executions` | integer | - | a number | Runs per task, the first plus retries |
| `exec.telemetry_stale_seconds` | number | - | a number | Age at which worker telemetry is ignored (seconds) |
| `exec.tick_interval_seconds` | number | - | a number | Scheduler pass interval (seconds) |
| `exec.weight_device` | number | - | a number | Scheduling weight: suitable device |
| `exec.weight_headroom` | number | - | a number | Scheduling weight: free capacity |
| `exec.weight_load` | number | - | a number | Scheduling weight: current load |
| `exec.weight_locality` | number | - | a number | Scheduling weight: data already on the node |
| `exec.worker_concurrency` | integer | - | a number | Tasks one worker runs at once |

## Intake

| Key | Kind | Default | Accepted | Meaning |
|---|---|---|---|---|
| `intake.render_workflow_key` | text | - | lowercase letters, digits, - and _ | The published workflow a package with a render bundle starts; empty: the one above |
| `intake.workflow_key` | text | - | lowercase letters, digits, - and _ | The published workflow an accepted editorial package starts |

## Notifikasi

| Key | Kind | Default | Accepted | Meaning |
|---|---|---|---|---|
| `exec.hold_reminder_seconds` | number | - | a number | Time before a reminder for a held task (seconds) |
| `notify.action` | boolean | - | true, false | Decisions requiring attention |
| `notify.completion` | boolean | - | true, false | Completed videos in summaries |
| `notify.critical` | boolean | - | true, false | Critical interruptions and restoration |
| `notify.daily` | boolean | - | true, false | Send daily digest |
| `notify.daily_at` | text | - | HH:MM | Daily delivery time |
| `notify.dashboard_base_url` | text | - | an http or https address | Dashboard address linked from notifications |
| `notify.failure` | boolean | - | true, false | Task failures and holds |
| `notify.publication` | boolean | - | true, false | Publication results |
| `notify.quiet` | boolean | - | true, false | Enable quiet hours |
| `notify.quiet_hours` | integer | - | 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23 | Quiet duration (hours) |
| `notify.quiet_start` | text | - | HH:MM | Quiet hours start |
| `notify.recovery` | boolean | - | true, false | Automatic recovery in summaries |
| `notify.repeat` | boolean | - | true, false | Repeat reminders while tasks remain held |
| `notify.telegram_chat_id` | text | - | a number, or @name | Telegram chat that receives HOLD notifications |
| `notify.timezone` | text | - | Africa/Abidjan, Africa/Accra, Africa/Addis_Ababa, Africa/Algiers, Africa/Asmara, Africa/Asmera, Africa/Bamako, Africa/Bangui, Africa/Banjul, Africa/Bissau, Africa/Blantyre, Africa/Brazzaville, Africa/Bujumbura, Africa/Cairo, Africa/Casablanca, Africa/Ceuta, Africa/Conakry, Africa/Dakar, Africa/Dar_es_Salaam, Africa/Djibouti, Africa/Douala, Africa/El_Aaiun, Africa/Freetown, Africa/Gaborone, Africa/Harare, Africa/Johannesburg, Africa/Juba, Africa/Kampala, Africa/Khartoum, Africa/Kigali, Africa/Kinshasa, Africa/Lagos, Africa/Libreville, Africa/Lome, Africa/Luanda, Africa/Lubumbashi, Africa/Lusaka, Africa/Malabo, Africa/Maputo, Africa/Maseru, Africa/Mbabane, Africa/Mogadishu, Africa/Monrovia, Africa/Nairobi, Africa/Ndjamena, Africa/Niamey, Africa/Nouakchott, Africa/Ouagadougou, Africa/Porto-Novo, Africa/Sao_Tome, Africa/Timbuktu, Africa/Tripoli, Africa/Tunis, Africa/Windhoek, America/Adak, America/Anchorage, America/Anguilla, America/Antigua, America/Araguaina, America/Argentina/Buenos_Aires, America/Argentina/Catamarca, America/Argentina/ComodRivadavia, America/Argentina/Cordoba, America/Argentina/Jujuy, America/Argentina/La_Rioja, America/Argentina/Mendoza, America/Argentina/Rio_Gallegos, America/Argentina/Salta, America/Argentina/San_Juan, America/Argentina/San_Luis, America/Argentina/Tucuman, America/Argentina/Ushuaia, America/Aruba, America/Asuncion, America/Atikokan, America/Atka, America/Bahia, America/Bahia_Banderas, America/Barbados, America/Belem, America/Belize, America/Blanc-Sablon, America/Boa_Vista, America/Bogota, America/Boise, America/Buenos_Aires, America/Cambridge_Bay, America/Campo_Grande, America/Cancun, America/Caracas, America/Catamarca, America/Cayenne, America/Cayman, America/Chicago, America/Chihuahua, America/Ciudad_Juarez, America/Coral_Harbour, America/Cordoba, America/Costa_Rica, America/Coyhaique, America/Creston, America/Cuiaba, America/Curacao, America/Danmarkshavn, America/Dawson, America/Dawson_Creek, America/Denver, America/Detroit, America/Dominica, America/Edmonton, America/Eirunepe, America/El_Salvador, America/Ensenada, America/Fort_Nelson, America/Fort_Wayne, America/Fortaleza, America/Glace_Bay, America/Godthab, America/Goose_Bay, America/Grand_Turk, America/Grenada, America/Guadeloupe, America/Guatemala, America/Guayaquil, America/Guyana, America/Halifax, America/Havana, America/Hermosillo, America/Indiana/Indianapolis, America/Indiana/Knox, America/Indiana/Marengo, America/Indiana/Petersburg, America/Indiana/Tell_City, America/Indiana/Vevay, America/Indiana/Vincennes, America/Indiana/Winamac, America/Indianapolis, America/Inuvik, America/Iqaluit, America/Jamaica, America/Jujuy, America/Juneau, America/Kentucky/Louisville, America/Kentucky/Monticello, America/Knox_IN, America/Kralendijk, America/La_Paz, America/Lima, America/Los_Angeles, America/Louisville, America/Lower_Princes, America/Maceio, America/Managua, America/Manaus, America/Marigot, America/Martinique, America/Matamoros, America/Mazatlan, America/Mendoza, America/Menominee, America/Merida, America/Metlakatla, America/Mexico_City, America/Miquelon, America/Moncton, America/Monterrey, America/Montevideo, America/Montreal, America/Montserrat, America/Nassau, America/New_York, America/Nipigon, America/Nome, America/Noronha, America/North_Dakota/Beulah, America/North_Dakota/Center, America/North_Dakota/New_Salem, America/Nuuk, America/Ojinaga, America/Panama, America/Pangnirtung, America/Paramaribo, America/Phoenix, America/Port-au-Prince, America/Port_of_Spain, America/Porto_Acre, America/Porto_Velho, America/Puerto_Rico, America/Punta_Arenas, America/Rainy_River, America/Rankin_Inlet, America/Recife, America/Regina, America/Resolute, America/Rio_Branco, America/Rosario, America/Santa_Isabel, America/Santarem, America/Santiago, America/Santo_Domingo, America/Sao_Paulo, America/Scoresbysund, America/Shiprock, America/Sitka, America/St_Barthelemy, America/St_Johns, America/St_Kitts, America/St_Lucia, America/St_Thomas, America/St_Vincent, America/Swift_Current, America/Tegucigalpa, America/Thule, America/Thunder_Bay, America/Tijuana, America/Toronto, America/Tortola, America/Vancouver, America/Virgin, America/Whitehorse, America/Winnipeg, America/Yakutat, America/Yellowknife, Antarctica/Casey, Antarctica/Davis, Antarctica/DumontDUrville, Antarctica/Macquarie, Antarctica/Mawson, Antarctica/McMurdo, Antarctica/Palmer, Antarctica/Rothera, Antarctica/South_Pole, Antarctica/Syowa, Antarctica/Troll, Antarctica/Vostok, Arctic/Longyearbyen, Asia/Aden, Asia/Almaty, Asia/Amman, Asia/Anadyr, Asia/Aqtau, Asia/Aqtobe, Asia/Ashgabat, Asia/Ashkhabad, Asia/Atyrau, Asia/Baghdad, Asia/Bahrain, Asia/Baku, Asia/Bangkok, Asia/Barnaul, Asia/Beirut, Asia/Bishkek, Asia/Brunei, Asia/Calcutta, Asia/Chita, Asia/Choibalsan, Asia/Chongqing, Asia/Chungking, Asia/Colombo, Asia/Dacca, Asia/Damascus, Asia/Dhaka, Asia/Dili, Asia/Dubai, Asia/Dushanbe, Asia/Famagusta, Asia/Gaza, Asia/Harbin, Asia/Hebron, Asia/Ho_Chi_Minh, Asia/Hong_Kong, Asia/Hovd, Asia/Irkutsk, Asia/Istanbul, Asia/Jakarta, Asia/Jayapura, Asia/Jerusalem, Asia/Kabul, Asia/Kamchatka, Asia/Karachi, Asia/Kashgar, Asia/Kathmandu, Asia/Katmandu, Asia/Khandyga, Asia/Kolkata, Asia/Krasnoyarsk, Asia/Kuala_Lumpur, Asia/Kuching, Asia/Kuwait, Asia/Macao, Asia/Macau, Asia/Magadan, Asia/Makassar, Asia/Manila, Asia/Muscat, Asia/Nicosia, Asia/Novokuznetsk, Asia/Novosibirsk, Asia/Omsk, Asia/Oral, Asia/Phnom_Penh, Asia/Pontianak, Asia/Pyongyang, Asia/Qatar, Asia/Qostanay, Asia/Qyzylorda, Asia/Rangoon, Asia/Riyadh, Asia/Saigon, Asia/Sakhalin, Asia/Samarkand, Asia/Seoul, Asia/Shanghai, Asia/Singapore, Asia/Srednekolymsk, Asia/Taipei, Asia/Tashkent, Asia/Tbilisi, Asia/Tehran, Asia/Tel_Aviv, Asia/Thimbu, Asia/Thimphu, Asia/Tokyo, Asia/Tomsk, Asia/Ujung_Pandang, Asia/Ulaanbaatar, Asia/Ulan_Bator, Asia/Urumqi, Asia/Ust-Nera, Asia/Vientiane, Asia/Vladivostok, Asia/Yakutsk, Asia/Yangon, Asia/Yekaterinburg, Asia/Yerevan, Atlantic/Azores, Atlantic/Bermuda, Atlantic/Canary, Atlantic/Cape_Verde, Atlantic/Faeroe, Atlantic/Faroe, Atlantic/Jan_Mayen, Atlantic/Madeira, Atlantic/Reykjavik, Atlantic/South_Georgia, Atlantic/St_Helena, Atlantic/Stanley, Australia/ACT, Australia/Adelaide, Australia/Brisbane, Australia/Broken_Hill, Australia/Canberra, Australia/Currie, Australia/Darwin, Australia/Eucla, Australia/Hobart, Australia/LHI, Australia/Lindeman, Australia/Lord_Howe, Australia/Melbourne, Australia/NSW, Australia/North, Australia/Perth, Australia/Queensland, Australia/South, Australia/Sydney, Australia/Tasmania, Australia/Victoria, Australia/West, Australia/Yancowinna, Brazil/Acre, Brazil/DeNoronha, Brazil/East, Brazil/West, CET, CST6CDT, Canada/Atlantic, Canada/Central, Canada/Eastern, Canada/Mountain, Canada/Newfoundland, Canada/Pacific, Canada/Saskatchewan, Canada/Yukon, Chile/Continental, Chile/EasterIsland, Cuba, EET, EST, EST5EDT, Egypt, Eire, Etc/GMT, Etc/GMT+0, Etc/GMT+1, Etc/GMT+10, Etc/GMT+11, Etc/GMT+12, Etc/GMT+2, Etc/GMT+3, Etc/GMT+4, Etc/GMT+5, Etc/GMT+6, Etc/GMT+7, Etc/GMT+8, Etc/GMT+9, Etc/GMT-0, Etc/GMT-1, Etc/GMT-10, Etc/GMT-11, Etc/GMT-12, Etc/GMT-13, Etc/GMT-14, Etc/GMT-2, Etc/GMT-3, Etc/GMT-4, Etc/GMT-5, Etc/GMT-6, Etc/GMT-7, Etc/GMT-8, Etc/GMT-9, Etc/GMT0, Etc/Greenwich, Etc/UCT, Etc/UTC, Etc/Universal, Etc/Zulu, Europe/Amsterdam, Europe/Andorra, Europe/Astrakhan, Europe/Athens, Europe/Belfast, Europe/Belgrade, Europe/Berlin, Europe/Bratislava, Europe/Brussels, Europe/Bucharest, Europe/Budapest, Europe/Busingen, Europe/Chisinau, Europe/Copenhagen, Europe/Dublin, Europe/Gibraltar, Europe/Guernsey, Europe/Helsinki, Europe/Isle_of_Man, Europe/Istanbul, Europe/Jersey, Europe/Kaliningrad, Europe/Kiev, Europe/Kirov, Europe/Kyiv, Europe/Lisbon, Europe/Ljubljana, Europe/London, Europe/Luxembourg, Europe/Madrid, Europe/Malta, Europe/Mariehamn, Europe/Minsk, Europe/Monaco, Europe/Moscow, Europe/Nicosia, Europe/Oslo, Europe/Paris, Europe/Podgorica, Europe/Prague, Europe/Riga, Europe/Rome, Europe/Samara, Europe/San_Marino, Europe/Sarajevo, Europe/Saratov, Europe/Simferopol, Europe/Skopje, Europe/Sofia, Europe/Stockholm, Europe/Tallinn, Europe/Tirane, Europe/Tiraspol, Europe/Ulyanovsk, Europe/Uzhgorod, Europe/Vaduz, Europe/Vatican, Europe/Vienna, Europe/Vilnius, Europe/Volgograd, Europe/Warsaw, Europe/Zagreb, Europe/Zaporozhye, Europe/Zurich, Factory, GB, GB-Eire, GMT, GMT+0, GMT-0, GMT0, Greenwich, HST, Hongkong, Iceland, Indian/Antananarivo, Indian/Chagos, Indian/Christmas, Indian/Cocos, Indian/Comoro, Indian/Kerguelen, Indian/Mahe, Indian/Maldives, Indian/Mauritius, Indian/Mayotte, Indian/Reunion, Iran, Israel, Jamaica, Japan, Kwajalein, Libya, MET, MST, MST7MDT, Mexico/BajaNorte, Mexico/BajaSur, Mexico/General, NZ, NZ-CHAT, Navajo, PRC, PST8PDT, Pacific/Apia, Pacific/Auckland, Pacific/Bougainville, Pacific/Chatham, Pacific/Chuuk, Pacific/Easter, Pacific/Efate, Pacific/Enderbury, Pacific/Fakaofo, Pacific/Fiji, Pacific/Funafuti, Pacific/Galapagos, Pacific/Gambier, Pacific/Guadalcanal, Pacific/Guam, Pacific/Honolulu, Pacific/Johnston, Pacific/Kanton, Pacific/Kiritimati, Pacific/Kosrae, Pacific/Kwajalein, Pacific/Majuro, Pacific/Marquesas, Pacific/Midway, Pacific/Nauru, Pacific/Niue, Pacific/Norfolk, Pacific/Noumea, Pacific/Pago_Pago, Pacific/Palau, Pacific/Pitcairn, Pacific/Pohnpei, Pacific/Ponape, Pacific/Port_Moresby, Pacific/Rarotonga, Pacific/Saipan, Pacific/Samoa, Pacific/Tahiti, Pacific/Tarawa, Pacific/Tongatapu, Pacific/Truk, Pacific/Wake, Pacific/Wallis, Pacific/Yap, Poland, Portugal, ROC, ROK, Singapore, Turkey, UCT, US/Alaska, US/Aleutian, US/Arizona, US/Central, US/East-Indiana, US/Eastern, US/Hawaii, US/Indiana-Starke, US/Michigan, US/Mountain, US/Pacific, US/Samoa, UTC, Universal, W-SU, WET, Zulu, localtime | Notification time zone |
| `notify.weekday` | text | - | Monday, Tuesday, Wednesday, Thursday, Friday, Saturday, Sunday | Weekly delivery day |
| `notify.weekly` | boolean | - | true, false | Send weekly digest |
| `notify.weekly_at` | text | - | HH:MM | Weekly delivery time |

## Proteksi video

| Key | Kind | Default | Accepted | Meaning |
|---|---|---|---|---|
| `protection.logo.opacity` | number | - | 0.5 to 1 | How solid the shared logo is drawn; it is raised where it would fade into the picture |
| `protection.logo.width_percent` | number | - | 4 to 8 | Width of the shared logo, as a percent of the video's width; a wide video uses three quarters of it |

## Publikasi

| Key | Kind | Default | Accepted | Meaning |
|---|---|---|---|---|
| `publish.tiktok.enabled` | boolean | - | true, false | Allow new TikTok sends through the Accounts API; status checks continue when off |
| `publish.tiktok.media_origin` | text | - | an https origin without a path, such as https://media.example.org, or empty | Owned HTTPS origin where TikTok may fetch approved media; empty until set |
| `publish.tiktok.media_ttl_minutes` | integer | - | 30 to 1440; 90 is the default and 30 the operational floor | How long a TikTok media transfer link stays valid (minutes) |
| `publish.youtube.category_id` | text | - | a number, such as 27 (Education) or 22 (People and Blogs) | YouTube category ID of an uploaded video |
| `publish.youtube.privacy` | text | - | private, unlisted, or public | Who can see a video right after it is uploaded to YouTube |

## Sistem

| Key | Kind | Default | Accepted | Meaning |
|---|---|---|---|---|
| `features.publishing` | boolean | - | true, false | Whether this install may hand a video to a destination; off pauses every upload |
| `system.session_hours` | integer | - | 4, 8, 12, 24 | Hours an owner login lasts before the password is asked again |

## Skill

| Key | Kind | Default | Accepted | Meaning |
|---|---|---|---|---|
| `studio.skill.repair_attempts` | integer | - | 0, 1, 2 | Maximum AI attempts to resolve ambiguous skill document references |

## Studio

| Key | Kind | Default | Accepted | Meaning |
|---|---|---|---|---|
| `studio.cost.daily_usd` | number | - | a number of dollars, more than 0 | Most Studio may spend on AI tasks in one day (UTC), in US dollars; empty: no limit |
| `studio.cost.preset_daily_usd` | number | - | a number of dollars, more than 0 | Most one Studio preset may spend on AI tasks in one day (UTC); empty: no limit |
| `studio.cost.video_usd` | number | - | a number of dollars, more than 0 | Most one Video may cost in all its AI tasks; empty: no limit |
| `studio.publish.privacy` | text | - | private only: a public or unlisted video needs your approval in the Terbit tab | Who can see a Studio video that goes out without your approval; only private is allowed, a public or unlisted video needs your approval |
| `studio.schedule.backlog_limit` | number | - | a number of Videos, more than 0; empty keeps 3 | Most Videos one schedule leaves open (not yet at intake) before it stops starting new topics; empty: 3. A Video waiting for you never stops the next topic |
| `studio.skills.repo_ref` | text | main | a branch name such as main | Branch of the skills repository to follow |
| `studio.skills.repo_url` | text | https://github.com/udienz/video-skills | an https://github.com/owner/repo address, or empty | GitHub repository whose skills/ folder is installed and kept current; empty: off |
| `studio.skills.sync_minutes` | integer | 15 | whole minutes from 1 to 1440 | Minutes between checks of the skills repository |
| `studio.token.daily_million` | number | - | a number of million tokens, 0 or more | Most AI tokens Studio may use in one day (UTC), in millions; empty or 0: no limit |
| `studio.token.video_million` | number | - | a number of million tokens, 0 or more | Most AI tokens one Video may use in all its AI tasks, in millions; empty: 12, 0: no limit |

## Studio: Produksi

| Key | Kind | Default | Accepted | Meaning |
|---|---|---|---|---|
| `studio.animation.2d_enabled` | boolean | - | true, false | Allow Studio 2D animation after acceptance; a compatible online worker is still required |
| `studio.image.base_url` | text | - | an http or https address, such as http://127.0.0.1:20128/v1 | Address of the OpenAI-compatible image router (9Router) the Studio runner calls, ending in /v1; its key is the credential studio.image_api_key |
| `studio.image.fallback_base_url` | text | - | an http or https address ending in /v1, or empty for no fallback | Second image provider the runner may call when the first one fails: a local GPU when the cloud is out of quota, or the cloud when the local engine is busy; empty disables it; its key is the credential studio.image_fallback_api_key |
| `studio.image.fallback_model` | text | - | a model name the second provider lists, or empty | Image model of the second provider; empty when no fallback is configured |
| `studio.image.model` | text | - | a model name the router lists, such as gpt-image-1 | Image model the router is asked for |
| `studio.image.price_usd` | number | - | a number of dollars from 0 to 100 | Price of one AI image in US dollars, for the cost ledger (the router reports none) |
| `studio.image.strategy` | text | - | ai_first or stock_first | Where a scene picture comes from first: an AI image, or stock footage |
| `studio.package.nearby_picture` | boolean | - | true, false | Let a scene without a picture show the picture of the nearest scene, with a warning; photos and evidence still hold the package |
| `studio.render.long_limit_minutes` | integer | - | 10, 15, 20 | Longest long video a render accepts, in minutes of narration |
| `studio.render.renderer` | text | - | hyperframes, remotion, or auto | Renderer a Studio package asks for: hyperframes, remotion, or auto for the first enabled backend that draws every feature the bundle needs |
| `studio.session.limit_minutes` | integer | - | 30, 45, 60, 90 | Minutes a Studio session may write documents (develop, revise, translate) |
| `studio.submission.max_kib` | integer | - | 256, 512, 1024, 1536, 1920 | Largest editorial submission an outside agent may send, in KiB |
| `studio.token.price_idr` | number | - | a number of rupiah from 0 to 10000000 | Price of a million AI tokens in rupiah, to estimate the cost of sessions whose provider reports no price; 0 shows no estimate |
| `studio.tts.engine` | text | - | libra | Voice engine of Studio renders; empty: the voice of the production workflow |
| `studio.tts.model` | text | - | the model of the engine: Libra-TTS (libra) | Voice model of that engine: each engine has one, and it must be that engine's |
| `studio.tts.voice` | text | - | a Libra voice: nina, sofia, aliya, maya, omar, jon, bob, sam | Preset voice (Libra only; refused for another engine) |

## Visual: Akuisisi

| Key | Kind | Default | Accepted | Meaning |
|---|---|---|---|---|
| `visual.acquire.enabled` | boolean | - | true, false | Let acquisition jobs call the router; off keeps the factory path only |
| `visual.acquire.max_download_mb` | integer | - | 1 to 100 | Largest model file a model search may download (MB) |
| `visual.acquire.max_minutes` | integer | - | 1 to 15 | Longest time one model search may take (minutes) |
| `visual.acquire.max_tokens` | integer | - | 1000 to 60000 | Most AI tokens one model search may use |
| `visual.acquire.router_base_url` | text | - | an http or https address ending in /v1, such as http://9router:20128/v1 | Address of the OpenAI-compatible acquisition router (9Router), ending in /v1; its key is the credential visual.acquire_router_api_key |
| `visual.acquire.router_model` | text | - | a model name the router lists, such as kgw/kilo-auto/free | Model the acquisition router is asked for, one model id the router lists; the router alone picks its provider fallback |

## Visual: Batas

| Key | Kind | Default | Accepted | Meaning |
|---|---|---|---|---|
| `visual.gate.min_disk_gb` | integer | - | 1 to 500 | Free disk that must remain before more asset work starts (GB) |
| `visual.gate.min_memory_gb` | integer | - | 1 to 64 | Free memory that must remain before more asset work starts (GB); empty: a quarter of the machine |
| `visual.import.max_file_mb` | integer | - | 1 to 100; the render worker takes no larger model | Largest file one import item may have (MB) |
| `visual.import.max_items` | integer | - | 1 to 500 | Most items one import takes |
| `visual.import.max_texture` | integer | - | 1024, 2048, 4096 | Longest side of a texture in an imported 3D model (pixels) |
| `visual.preview.seconds` | integer | - | 1 to 20 | Length of a preview clip (seconds) |
| `visual.preview.size` | text | - | 1080x1920, 1920x1080 | Shape of a preview clip (width x height) |

## Visual: Karakter

| Key | Kind | Default | Accepted | Meaning |
|---|---|---|---|---|
| `studio.humanoid.boy` | text | - | a visual asset version, or procedural for the built-in figure | Registered model that draws a boy in new videos; empty: the approved one |
| `studio.humanoid.boy_colours` | text | - | slot=#rrggbb pairs separated by commas, such as top=#33aa66 | Colours of that boy; empty: the colours of the model |
| `studio.humanoid.girl` | text | - | a visual asset version, or procedural for the built-in figure | Registered model that draws a girl in new videos; empty: the approved one |
| `studio.humanoid.girl_colours` | text | - | slot=#rrggbb pairs separated by commas, such as top=#33aa66 | Colours of that girl; empty: the colours of the model |
| `studio.humanoid.man` | text | - | a visual asset version, or procedural for the built-in figure | Registered model that draws a man in new videos; empty: the approved one |
| `studio.humanoid.man_colours` | text | - | slot=#rrggbb pairs separated by commas, such as top=#33aa66 | Colours of that man; empty: the colours of the model |
| `studio.humanoid.woman` | text | - | a visual asset version, or procedural for the built-in figure | Registered model that draws a woman in new videos; empty: the approved one |
| `studio.humanoid.woman_colours` | text | - | slot=#rrggbb pairs separated by commas, such as top=#33aa66 | Colours of that woman; empty: the colours of the model |

## Visual: Model 3D

| Key | Kind | Default | Accepted | Meaning |
|---|---|---|---|---|
| `visual.model3d.generate` | boolean | - | true, false | Generate a 3D model (Sculta) when the library and the catalogs have none |
| `visual.model3d.generate_minutes` | integer | - | 5 to 120 | Extra time a video waits for a generated 3D model (minutes) |
| `visual.model3d.judge_model` | text | - | Used for current text recipe authoring; also used to check images only in inherited mode. Blank uses the shared Text Router's configured model. | Model override for recipe authoring / inherited vision |
| `visual.model3d.max_render_triangles` | integer | - | 50000 to 500000 | Most faces a 3D model may have when it is rendered; a larger catalog model is shrunk to fit |
| `visual.model3d.max_source_triangles` | integer | - | 50000 to 500000 | Most faces a catalog model may have before it is shrunk to the render budget |
| `visual.model3d.shrink_minutes` | integer | - | 5 to 1440 | Time limit to shrink a catalog model over the triangle budget (minutes) |
| `visual.model3d.spin_rpm` | number | - | 0.1 to 30 | Turns per minute of a still model whose choreography asks it to rotate rigidly |
| `visual.model3d.wait_minutes` | integer | - | 0 to 240; 0 does not wait | Longest time a video waits for its 3D models before it uses pictures (minutes) |
