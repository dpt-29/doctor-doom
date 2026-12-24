// OHIF 3.11 không dựng được các nhóm đo thể tích tham chiếu SEG của LungAssist.
// Dùng chính trình đọc DICOMweb trong ô SR, chỉ cho Comprehensive3DSR của dự án.
let createElement;
let releaseReport;
const srExtension = '@ohif/extension-cornerstone-dicom-sr';
const srViewport = srExtension + '.viewportModule.dicom-sr';
const srHandler = srExtension + '.sopClassHandlerModule.dicom-sr-3d';

// Segmentation của OHIF 3.11 chỉ đăng ký CT, SEG và RT. Giữ nguyên công cụ
// của chế độ này, bổ sung cùng bộ xử lý Comprehensive3DSR như Basic Viewer.
const segmentationMode = {
  id: '@ohif/mode-segmentation',
  async modeFactory(options) {
    const [base] = await options.loadModules([segmentationMode.id]);
    const mode = await base.modeFactory(options);
    if (mode.sopClassHandlers.includes(srHandler)) return mode;
    return {
      ...mode,
      extensions: { ...mode.extensions, [srExtension]: '^3.0.0' },
      sopClassHandlers: [...mode.sopClassHandlers, srHandler],
      routes: mode.routes.map(route => ({
        ...route,
        layoutTemplate(args) {
          const layout = route.layoutTemplate(args);
          layout.props.viewports.push({ namespace: srViewport, displaySetsToDisplay: [srHandler] });
          return layout;
        },
      })),
    };
  },
};

function isLungReport(set) {
  return set?.instance?.Manufacturer === 'LungAssist'
    && set.SOPClassHandlerId === srHandler;
}
const lungAssistSR = {
  id: 'lungassist-sr',
  onModeEnter({ extensionManager, servicesManager }) {
    releaseReport?.();
    const viewport = extensionManager.getModuleEntry(srViewport);
    if (!viewport) return;
    const Original = viewport.component;
    // Lesion groups referencing a SEG have no per-NUM geometry for OHIF's
    // measurement tracker. Keep them read-only in the report viewport.
    const service = servicesManager.services.displaySetService;
    const prepare = sets => {
      for (const set of sets.filter(isLungReport)) {
        set.isRehydratable = false;
        set.load = undefined;
      }
    };
    prepare(service.getActiveDisplaySets());
    const subscription = service.subscribe(service.EVENTS.DISPLAY_SETS_ADDED,
      ({ displaySetsAdded }) => prepare(displaySetsAdded));
    releaseReport = () => {
      subscription.unsubscribe();
      viewport.component = Original;
      releaseReport = null;
    };
    viewport.component = function LungAssistReport(props) {
      const sr = props.displaySets?.[0];
      if (createElement && isLungReport(sr)) {
        const query = new URLSearchParams({ study: sr.StudyInstanceUID, series: sr.SeriesInstanceUID });
        return createElement('iframe', {
          title: 'Số đo SR của ca đang mở', src: '/sr/?' + query,
          style: { width: '100%', height: '100%', border: 0, background: 'white' },
        });
      }
      return createElement ? createElement(Original, props) : Original(props);
    };
  },
  onModeExit() { releaseReport?.(); },
};

window.config = {
  routerBasename: '/',
  showStudyList: true,
  whiteLabeling: {
    createLogoComponentFn(React) {
      createElement = React.createElement;
      const study = new URLSearchParams(location.search).get('StudyInstanceUIDs');
      return study ? React.createElement('a', {
        href: '/sr/?study=' + encodeURIComponent(study), target: '_blank', rel: 'noopener noreferrer',
        style: { color: 'white', padding: '4px 8px' },
      }, 'Đọc số đo SR') : React.createElement('strong', null, 'LungAssist');
    },
  },
  extensions: [lungAssistSR],
  modes: ['@ohif/mode-longitudinal', segmentationMode],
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
