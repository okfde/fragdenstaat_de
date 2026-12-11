/* global CKEDITOR */

/*
 * Workarounds for CKEditor options that djangocms_text forces.
 *
 * djangocms_text (private/js/cms.ckeditor4.js) overwrites removePlugins with
 * its own values, so setting them in TEXT_EDITOR_SETTINGS has no effect.
 *
 * CKEditor fires "configLoaded" after that config is assembled, but before it
 * loads plugins, so adjusting the config there takes effect.
 *
 * Loaded via fragdenstaat_de/theme/editor.py.
 */
CKEDITOR.on('instanceCreated', function (evt) {
  const editor = evt.editor

  editor.on('configLoaded', function () {
    const config = editor.config

    // Plugins: re-enable the Source button.
    config.removePlugins = config.removePlugins
      .split(',')
      .filter((name) => name && name !== 'sourcearea')
      .join(',')
  })
})
