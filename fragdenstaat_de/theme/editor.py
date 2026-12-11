from djangocms_text.contrib.text_ckeditor4 import ckeditor4

ckeditor4.inline_editing = False

# Workarounds for CKEditor options that djangocms_text forces.
ckeditor4.js = (*ckeditor4.js, "js/cms/ckeditor.overrides.js")
