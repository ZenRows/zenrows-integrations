const perform = async (z, bundle) => {
  let params = {
    apikey: bundle.authData.apikey,
    autoparse: 'true',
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
    description:
      "Get a JSON with the page's data. For most popular websites only.",
    hidden: false,
    label: 'Scraping a URL With Autoparse',
  },
  key: 'scrape_url',
  noun: 'URL',
  operation: {
    inputFields: [
      {
        key: 'url',
        label: 'URL',
        type: 'string',
        default: 'https://httpbin.io/anything',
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
      args: {},
      headers: {
        Accept: [
          'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7',
        ],
        'Accept-Encoding': ['gzip, deflate, br'],
        'Accept-Language': ['en-US,en;q=0.9'],
        Connection: ['keep-alive'],
        Host: ['httpbin.io'],
        'Sec-Ch-Ua': [
          '"Not.A/Brand";v="8", "Chromium";v="114", "Google Chrome";v="114"',
        ],
        'Sec-Ch-Ua-Mobile': ['?0'],
        'Sec-Ch-Ua-Platform': ['"Windows"'],
        'Sec-Fetch-Dest': ['document'],
        'Sec-Fetch-Mode': ['navigate'],
        'Sec-Fetch-Site': ['none'],
        'Sec-Fetch-User': ['?1'],
        'Upgrade-Insecure-Requests': ['1'],
        'User-Agent': [
          'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36',
        ],
      },
      origin: 'aaa.bbb.194.241:55645',
      url: 'http://httpbin.io/anything',
      data: 'data:application/octet-stream;base64,',
      files: null,
      form: null,
      json: null,
    },
    perform: perform,
  },
};
