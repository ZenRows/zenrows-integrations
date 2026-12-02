const authentication = require('./authentication');
const scrapeUrlCreate = require('./creates/scrape_url.js');
const scrapeUrlSelectorsCreate = require('./creates/scrape_url_selectors.js');
const scrapeUrlHtmlCreate = require('./creates/scrape_url_html.js');

module.exports = {
  version: require('./package.json').version,
  platformVersion: require('zapier-platform-core').version,
  authentication: authentication,
  triggers: {},
  creates: {
    [scrapeUrlCreate.key]: scrapeUrlCreate,
    [scrapeUrlSelectorsCreate.key]: scrapeUrlSelectorsCreate,
    [scrapeUrlHtmlCreate.key]: scrapeUrlHtmlCreate,
  },
};
