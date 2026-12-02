const perform = async (z, bundle) => {
  let params = {
    apikey: bundle.authData.apikey,
    url: bundle.inputData.url,
    premium_proxy: bundle.inputData.premium_proxy,
    proxy_country: bundle.inputData.proxy_country,
    js_render: bundle.inputData.js_render,
    wait_for: bundle.inputData.wait_for,
    wait: bundle.inputData.wait,
    window_width: bundle.inputData.window_width,
    window_height: bundle.inputData.window_height,
    js_instructions: bundle.inputData.js_instructions,
    session_id: bundle.inputData.session_id,
    original_status: bundle.inputData.original_status,
  };

  if (bundle.inputData.mode) {
    params.mode = 'auto';
    delete params.premium_proxy;
    delete params.js_render;
  }

  params = Object.fromEntries(
    Object.entries(params).filter(([_, v]) => v != null),
  );

  const headers = {
    from_zapier: 'true',
  };

  const inputHeaders =
    bundle.inputData.custom_headers &&
    Object.entries(bundle.inputData.custom_headers);

  if (inputHeaders && inputHeaders.length > 0) {
    for (const [key, value] of inputHeaders) {
      headers[key] = value;
    }

    params.custom_headers = 'true';
  }

  const options = {
    url: 'https://api.zenrows.com/v1/',
    method: 'GET',
    headers,
    params,
  };

  return z.request(options).then((response) => {
    response.throwForStatus();

    const contentType =
      (response.headers && response.headers['content-type']) || '';

    const isJson = contentType.indexOf('application/json') !== -1;

    const data = isJson ? response.json : response.content;

    return { data };
  });
};

module.exports = {
  display: {
    description: 'Extract HTML data from a given URL.',
    hidden: false,
    label: 'Scraping a URL',
  },
  key: 'scrape_url_html',
  noun: 'URL',
  operation: {
    inputFields: [
      {
        key: 'url',
        label: 'URL',
        type: 'string',
        helpText: 'The URL of the page to scrape.',
        required: true,
        list: false,
        altersDynamicFields: false,
      },
      {
        key: 'mode',
        label: 'Adaptive Stealth Mode',
        type: 'boolean',
        helpText:
          'We automatically choose the cheapest settings that keep your success rate high.',
        required: false,
        list: false,
        altersDynamicFields: false,
      },
      {
        key: 'premium_proxy',
        label: 'Premium Proxy',
        type: 'boolean',
        helpText: 'Use premium proxies to make the request harder to block.',
        required: false,
        list: false,
        altersDynamicFields: false,
      },
      {
        key: 'proxy_country',
        label: 'Proxy Country',
        type: 'string',
        helpText: 'Geolocate premium proxies to a given country.',
        required: false,
        list: false,
        altersDynamicFields: false,
      },
      {
        key: 'custom_headers',
        label: 'Headers',
        helpText:
          'Add your own headers (User-Agent, Cookie, Referer...) to the request.',
        dict: true,
        required: false,
        altersDynamicFields: false,
      },
      {
        key: 'js_render',
        label: 'JavaScript Rendering',
        type: 'boolean',
        helpText:
          'Render the web page using JavaScript as a headless browser would.',
        required: false,
        list: false,
        altersDynamicFields: false,
      },
      {
        key: 'wait_for',
        label: 'Wait For Selector',
        type: 'string',
        helpText:
          'Wait for a given CSS Selector to load in the DOM before returning the content.',
        required: false,
        list: false,
        altersDynamicFields: false,
      },
      {
        key: 'wait',
        label: 'Wait Milliseconds',
        type: 'integer',
        helpText: 'Wait a fixed amount of time before returning the content.',
        required: false,
        list: false,
        altersDynamicFields: false,
      },
      {
        key: 'window_width',
        label: 'Window Width',
        type: 'integer',
        helpText: "Set browser's window width.",
        required: false,
        list: false,
        altersDynamicFields: false,
      },
      {
        key: 'window_height',
        label: 'Window Height',
        type: 'integer',
        helpText: "Set browser's window height.",
        required: false,
        list: false,
        altersDynamicFields: false,
      },
      {
        key: 'js_instructions',
        label: 'JavaScript Instructions',
        type: 'string',
        helpText:
          'Run actions and commands directly in the browser (click, scroll, etc.).',
        required: false,
        list: false,
        altersDynamicFields: false,
      },
      {
        key: 'session_id',
        label: 'Session ID',
        type: 'integer',
        helpText:
          'Send a Session ID number to use the same IP for each API Request for up to 10 minutes.',
        required: false,
        list: false,
        altersDynamicFields: false,
      },
      {
        key: 'original_status',
        label: 'Original Status',
        type: 'boolean',
        helpText:
          'Return the original HTTP status code provided by the website.',
        required: false,
        list: false,
        altersDynamicFields: false,
      },
    ],
    sample: {
      data: "<!DOCTYPE html>\n<html>\n  <head>\n  </head>\n  <body>\n      <h1>Herman Melville - Moby-Dick</h1>\n\n      <div>\n        <p>\n          Availing himself of the mild, summer-cool weather that now reigned in these latitudes, and in preparation for the peculiarly active pursuits shortly to be anticipated, Perth, the begrimed, blistered old blacksmith, had not removed his portable forge to the hold again, after concluding his contributory work for Ahab's leg, but still retained it on deck, fast lashed to ringbolts by the foremast; being now almost incessantly invoked by the headsmen, and harpooneers, and bowsmen to do some little job for them; altering, or repairing, or new shaping their various weapons and boat furniture. Often he would be surrounded by an eager circle, all waiting to be served; holding boat-spades, pike-heads, harpoons, and lances, and jealously watching his every sooty movement, as he toiled. Nevertheless, this old man's was a patient hammer wielded by a patient arm. No murmur, no impatience, no petulance did come from him. Silent, slow, and solemn; bowing over still further his chronically broken back, he toiled away, as if toil were life itself, and the heavy beating of his hammer the heavy beating of his heart. And so it was.—Most miserable! A peculiar walk in this old man, a certain slight but painful appearing yawing in his gait, had at an early period of the voyage excited the curiosity of the mariners. And to the importunity of their persisted questionings he had finally given in; and so it came to pass that every one now knew the shameful story of his wretched fate. Belated, and not innocently, one bitter winter's midnight, on the road running between two country towns, the blacksmith half-stupidly felt the deadly numbness stealing over him, and sought refuge in a leaning, dilapidated barn. The issue was, the loss of the extremities of both feet. Out of this revelation, part by part, at last came out the four acts of the gladness, and the one long, and as yet uncatastrophied fifth act of the grief of his life's drama. He was an old man, who, at the age of nearly sixty, had postponedly encountered that thing in sorrow's technicals called ruin. He had been an artisan of famed excellence, and with plenty to do; owned a house and garden; embraced a youthful, daughter-like, loving wife, and three blithe, ruddy children; every Sunday went to a cheerful-looking church, planted in a grove. But one night, under cover of darkness, and further concealed in a most cunning disguisement, a desperate burglar slid into his happy home, and robbed them all of everything. And darker yet to tell, the blacksmith himself did ignorantly conduct this burglar into his family's heart. It was the Bottle Conjuror! Upon the opening of that fatal cork, forth flew the fiend, and shrivelled up his home. Now, for prudent, most wise, and economic reasons, the blacksmith's shop was in the basement of his dwelling, but with a separate entrance to it; so that always had the young and loving healthy wife listened with no unhappy nervousness, but with vigorous pleasure, to the stout ringing of her young-armed old husband's hammer; whose reverberations, muffled by passing through the floors and walls, came up to her, not unsweetly, in her nursery; and so, to stout Labor's iron lullaby, the blacksmith's infants were rocked to slumber. Oh, woe on woe! Oh, Death, why canst thou not sometimes be timely? Hadst thou taken this old blacksmith to thyself ere his full ruin came upon him, then had the young widow had a delicious grief, and her orphans a truly venerable, legendary sire to dream of in their after years; and all of them a care-killing competency.\n        </p>\n      </div>\n  </body>\n</html>\n",
    },
    outputFields: [{ key: 'data', label: 'Data', type: 'string' }],
    perform: perform,
  },
};
