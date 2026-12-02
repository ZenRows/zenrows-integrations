module.exports = {
  type: 'custom',
  test: {
    headers: { 'X-Api-Key': '{{bundle.authData.apikey}}' },
    removeMissingValuesFrom: { body: false, params: false },
    url: 'https://api.zenrows.com/v1/subscriptions/self/details',
  },
  fields: [
    {
      computed: false,
      key: 'apikey',
      required: true,
      label: 'API Key',
      type: 'string',
      helpText:
        'Go to the [ZenRows Builder](https://app.zenrows.com/builder) to find your API Key.',
    },
  ],
  customConfig: {},
  connectionLabel: 'ZenRows',
};
