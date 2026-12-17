window.config = {
  routerBasename: '/',
  showStudyList: true,
  whiteLabeling: {
    createLogoComponentFn(React) {
      const study = new URLSearchParams(location.search).get('StudyInstanceUIDs');
      return study ? React.createElement('a', {
        href: '/sr/?study=' + encodeURIComponent(study), target: '_blank', rel: 'noopener noreferrer',
        style: { color: 'white', padding: '4px 8px' },
      }, 'Đọc số đo SR') : React.createElement('strong', null, 'LungAssist');
    },
  },
  extensions: [],
  modes: [],
  defaultDataSourceName: 'orthanc',
  dataSources: [{
    namespace: '@ohif/extension-default.dataSourcesModule.dicomweb',
    sourceName: 'orthanc',
    configuration: {
      friendlyName: 'LungAssist PACS',
      name: 'Orthanc',
      qidoRoot: '/dicom-web',
      wadoRoot: '/dicom-web',
      imageRendering: 'wadors',
      thumbnailRendering: 'wadors',
      enableStudyLazyLoad: true,
      qidoSupportsIncludeField: true,
      supportsFuzzyMatching: false,
      supportsWildcard: true,
    },
  }],
};
