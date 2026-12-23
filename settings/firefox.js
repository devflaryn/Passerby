// Firefox settings shared by every Passerby session.
//
// passerby/profile.py copies this file into each new profile as user.js, then
// appends the persona's own settings. Look up any name in about:config.
//
// THE RULE: a page must not be able to tell this from ordinary Firefox. Before
// adding a setting, ask whether a website can observe it. If it can, it needs
// to be something many real people have. See docs/PRIVACY.md.

// --- Tracking and fingerprinting -------------------------------------------
// Firefox's own "Strict" mode. It isolates cookies per site, blocks known
// trackers, strips tracking codes from links, randomizes canvas per profile and
// rounds off hardware details. Real people use it, so it does not stand out.
user_pref("browser.contentblocking.category", "strict");
// Deliberately off: resistFingerprinting makes you look like Tor Browser.
user_pref("privacy.resistFingerprinting", false);
// Deliberately off: these headers are rare, which makes them identifying.
user_pref("privacy.globalprivacycontrol.enabled", false);
user_pref("privacy.donottrackheader.enabled", false);

// --- Network ---------------------------------------------------------------
user_pref("dom.security.https_only_mode", true);
// Encrypted DNS, falling back to the system's when it fails.
user_pref("network.trr.mode", 2);
// Video calls still work, but cannot reveal addresses beyond the main route.
user_pref("media.peerconnection.ice.default_address_only", true);
user_pref("media.peerconnection.ice.proxy_only_if_behind_proxy", true);
// Do not contact sites before a link is actually opened.
user_pref("network.prefetch-next", false);
user_pref("network.dns.disablePrefetch", true);
user_pref("network.http.speculative-parallel-limit", 0);
user_pref("browser.urlbar.speculativeConnect.enabled", false);
user_pref("browser.places.speculativeConnect.enabled", false);
// Do not send keystrokes from the address bar to a search engine.
user_pref("browser.search.suggest.enabled", false);
user_pref("browser.urlbar.suggest.searches", false);
user_pref("browser.urlbar.quicksuggest.enabled", false);
user_pref("browser.urlbar.trending.featureGate", false);

// --- Reports back to Mozilla or Google -------------------------------------
user_pref("datareporting.healthreport.uploadEnabled", false);
user_pref("datareporting.policy.dataSubmissionEnabled", false);
user_pref("datareporting.usage.uploadEnabled", false);
user_pref("toolkit.telemetry.unified", false);
user_pref("toolkit.telemetry.enabled", false);
user_pref("app.normandy.enabled", false);
user_pref("app.shield.optoutstudies.enabled", false);
user_pref("nimbus.rollouts.enabled", false);
user_pref("browser.discovery.enabled", false);
user_pref("extensions.getAddons.showPane", false);
user_pref("extensions.htmlaboutaddons.recommendations.enabled", false);
user_pref("network.captive-portal-service.enabled", false);
user_pref("network.connectivity-service.enabled", false);
// Safe Browsing stays on using its local list. Only the check that would send
// details of each download to Google is off.
user_pref("browser.safebrowsing.downloads.remote.enabled", false);

// --- Nothing personal saved ------------------------------------------------
user_pref("signon.rememberSignons", false);
user_pref("browser.formfill.enable", false);
user_pref("extensions.formautofill.addresses.enabled", false);
user_pref("extensions.formautofill.creditCards.enabled", false);

// --- Lighter ---------------------------------------------------------------
user_pref("dom.ipc.processCount", 4);                  // shared web processes; default 8
user_pref("browser.sessionhistory.max_total_viewers", 2); // pages kept in memory for Back
user_pref("browser.tabs.unloadOnLowMemory", true);
user_pref("browser.newtabpage.enabled", false);
user_pref("browser.newtab.preload", false);
user_pref("browser.startup.preXulSkeletonUI", false);
user_pref("browser.ml.enable", false);
user_pref("browser.ml.chat.enabled", false);
user_pref("browser.ml.linkPreview.enabled", false);
user_pref("browser.translations.automaticallyPopup", false);

// --- Interface -------------------------------------------------------------
user_pref("toolkit.legacyUserProfileCustomizations.stylesheets", true); // load ui/*.css
user_pref("sidebar.verticalTabs", true);
user_pref("sidebar.visibility", "expand-on-hover");
user_pref("browser.toolbars.bookmarks.visibility", "never");
user_pref("browser.aboutwelcome.enabled", false);
user_pref("browser.startup.page", 1);
user_pref("browser.aboutConfig.showWarning", false);
user_pref("browser.warnOnQuitShortcut", false);
