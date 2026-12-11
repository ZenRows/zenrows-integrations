// The live app's authentication as the Zapier CLI converted it, carried over
// with two changes this repo forces: the name is spelled Zenrows, and the test
// URL's host comes from the published API spec instead of being written out.
module.exports = {
  type: 'custom',
  test: {
    headers: { 'X-Api-Key': '{{bundle.authData.apikey}}' },
    removeMissingValuesFrom: { body: false, params: false },
    url: {{api:GET /subscriptions/self/details server}} + '/subscriptions/self/details',
  },
  fields: [
    {
      computed: false,
      key: 'apikey',
      required: true,
      label: 'API Key',
      type: 'string',
      helpText:
        'Go to the [Zenrows Builder](https://app.zenrows.com/builder) to find your API Key.',
    },
  ],
  customConfig: {},
  connectionLabel: 'Zenrows',
};
