(() => {
  'use strict';

  const DRAFT_STORAGE_KEY = 'fvp_feedback_draft_v1';
  const API_ENDPOINT = '/api/v1/feedback';
  const MIN_MESSAGE_LEN = 5;
  const MAX_MESSAGE_LEN = 2500;
  const MAX_IMAGE_DIM = 1600;
  const MAX_RAW_UPLOAD_BYTES = 12 * 1024 * 1024;
  const MAX_ENCODED_DATA_URL_CHARS = 1_900_000;
  const SUPPORTED_IMAGE_TYPES = new Set(['image/png', 'image/jpeg', 'image/webp']);
  const DEFAULT_RECIPIENT = 'breezyflights.planner@gmail.com';

  const COPY = {
    he: {
      entryLabel: 'פידבק או דיווח תקלה',
      eyebrow: 'DISPATCH · TLV',
      dialogTitle: 'פידבק או דיווח תקלה',
      dialogSub: 'נשלח ישירות לצוות breezyflights',
      closeLabel: 'סגור',
      catLabel: 'על מה הפנייה?',
      cats: {
        bug: { icon: '🐞', label: 'תקלה / באג' },
        idea: { icon: '💡', label: 'רעיון לשיפור' },
        general: { icon: '💬', label: 'פידבק כללי' }
      },
      msgLabel: 'מה קרה או מה אפשר לשפר?',
      requiredTag: 'חובה',
      placeholders: {
        bug: 'תארו בקצרה מה עשיתם, מה קרה, ומה ציפיתם שיקרה...',
        idea: 'איזה שיפור או יכולת חדשה תעזור לכם בתכנון החופשה?',
        general: 'נשמח לשמוע מה עובד טוב ומה אפשר לשפר באתר...'
      },
      attachBtn: 'צירוף צילום מסך (אופציונלי)',
      attachHint: 'PNG / JPG / WebP · או הדבק עם Ctrl+V',
      attachedMetaPrefix: 'דחוס אוטומטית',
      removeBtn: 'הסר',
      emailLabel: 'אימייל לחזרה',
      optionalTag: 'אופציונלי',
      emailPlaceholder: 'name@example.com',
      authEmailNotePrefix: 'מחובר כ-',
      authEmailNoteSuffix: '(ממולא אוטומטית למענה)',
      contextLabel: 'צרף פרטים טכניים ופרטי החיפוש הנוכחי',
      contextToggleShow: 'צפה בפרטים ▾',
      contextToggleHide: 'הסתר פרטים ▴',
      draftHint: 'הטיוטה נשמרת אוטומטית אם תסגרו את החלון',
      cancelBtn: 'ביטול',
      sendBtn: 'שליחת פידבק',
      sendingBtn: 'שולח...',
      successBadge: 'הפנייה נשלחה לצוות',
      successTitle: 'תודה! קיבלנו את הפנייה שלך',
      successBody:
        'ההודעה נשלחה אל breezyflights.planner@gmail.com. אם השארת אימייל לחזרה, נחזור אליך בהקדם.',
      refLabel: 'מספר פנייה',
      newNoteBtn: 'שליחת פנייה נוספת',
      errShortMsg: 'כדאי לכתוב לפחות 5 תווים כדי שנבין איך לעזור.',
      errInvalidEmail: 'כתובת האימייל לחזרה אינה תקינה.',
      errBadImageType: 'אפשר לצרף רק תמונת PNG, JPEG או WebP.',
      errImageTooBig: 'התמונה גדולה מדי (מקסימום 1.5MB לאחר דחיסה).',
      errImageRead: 'לא הצלחנו לקרוא את התמונה שבחרת.',
      errRateLimitTitle: 'הגעת למגבלת השליחה השעתית',
      errRateLimitBody: 'אפשר לנסות שוב בעוד זמן קצר, או לשלוח ישירות דרך Gmail.',
      errServerTitle: 'לא הצלחנו לשלוח כרגע דרך השרת',
      errServerBody:
        'הטקסט שכתבת נשמר במלואו. אפשר לנסות שוב עכשיו, או לפתוח הודעה מוכנה ישירות ב-Gmail.',
      gmailFallbackBtn: 'פתיחה מוכנה ב-Gmail ↗',
      mailtoFallbackBtn: 'פתיחה באפליקציית המייל ↗'
    },
    en: {
      entryLabel: 'Feedback & bug report',
      eyebrow: 'DISPATCH · TLV',
      dialogTitle: 'Feedback & bug report',
      dialogSub: 'Sent directly to the breezyflights team',
      closeLabel: 'Close',
      catLabel: 'What is this about?',
      cats: {
        bug: { icon: '🐞', label: 'Bug report' },
        idea: { icon: '💡', label: 'Feature idea' },
        general: { icon: '💬', label: 'General feedback' }
      },
      msgLabel: 'What happened or what can we improve?',
      requiredTag: 'Required',
      placeholders: {
        bug: 'Briefly describe what you did, what happened, and what you expected...',
        idea: 'What improvement or feature would make trip planning easier?',
        general: 'Tell us what works well or what feels rough...'
      },
      attachBtn: 'Attach screenshot (optional)',
      attachHint: 'PNG / JPG / WebP · or paste with Ctrl+V',
      attachedMetaPrefix: 'auto-compressed',
      removeBtn: 'Remove',
      emailLabel: 'Reply email',
      optionalTag: 'Optional',
      emailPlaceholder: 'name@example.com',
      authEmailNotePrefix: 'Signed in as ',
      authEmailNoteSuffix: '(auto-filled for replies)',
      contextLabel: 'Include technical & current search details',
      contextToggleShow: 'View details ▾',
      contextToggleHide: 'Hide details ▴',
      draftHint: 'Draft is kept automatically if you close this dialog',
      cancelBtn: 'Cancel',
      sendBtn: 'Send feedback',
      sendingBtn: 'Sending...',
      successBadge: 'Dispatched to crew',
      successTitle: 'Thanks — your feedback was sent',
      successBody:
        'Your note was delivered to breezyflights.planner@gmail.com. If you included an email, we will reply soon.',
      refLabel: 'Reference',
      newNoteBtn: 'Send another note',
      errShortMsg: 'Please write at least 5 characters so we know how to help.',
      errInvalidEmail: 'Please enter a valid reply email address.',
      errBadImageType: 'Only PNG, JPEG, or WebP screenshots are supported.',
      errImageTooBig: 'Screenshot is too large (maximum 1.5 MB after compression).',
      errImageRead: 'Could not read the selected image.',
      errRateLimitTitle: 'Hourly feedback limit reached',
      errRateLimitBody: 'Please try again a bit later, or send directly via Gmail.',
      errServerTitle: 'Could not send through the server right now',
      errServerBody:
        'Your text is still saved below. You can try again now or open a pre-filled message directly in Gmail.',
      gmailFallbackBtn: 'Open pre-filled in Gmail ↗',
      mailtoFallbackBtn: 'Open in email app ↗'
    }
  };

  function getLocale() {
    const lang =
      typeof document !== 'undefined' && document.documentElement
        ? String(document.documentElement.getAttribute('lang') || '').toLowerCase()
        : 'he';
    return lang === 'en' ? 'en' : 'he';
  }

  function getAppState() {
    try {
      if (window.FVP_BRIDGE && typeof window.FVP_BRIDGE.getState === 'function') {
        return window.FVP_BRIDGE.getState() || {};
      }
    } catch (_err) {
      // Ignore bridge errors
    }
    return {};
  }

  function getSignedInEmail() {
    const appState = getAppState();
    const auth = appState.auth || {};
    if (auth.authenticated && auth.user && auth.user.email) {
      return String(auth.user.email).trim();
    }
    return '';
  }

  function getCsrfToken() {
    const appState = getAppState();
    const auth = appState.auth || {};
    if (auth.authenticated && auth.csrfToken) {
      return String(auth.csrfToken);
    }
    return '';
  }

  function readDraft() {
    try {
      if (typeof sessionStorage === 'undefined') return null;
      const raw = sessionStorage.getItem(DRAFT_STORAGE_KEY);
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      return parsed && typeof parsed === 'object' ? parsed : null;
    } catch (_err) {
      return null;
    }
  }

  function writeDraft() {
    try {
      if (typeof sessionStorage === 'undefined') return;
      const payload = {
        category: fbState.category,
        message: fbState.message,
        replyEmail: fbState.replyEmailTouched ? fbState.replyEmail : '',
        replyEmailTouched: fbState.replyEmailTouched
      };
      if (!payload.message && !payload.replyEmail && payload.category === 'bug') {
        sessionStorage.removeItem(DRAFT_STORAGE_KEY);
        return;
      }
      sessionStorage.setItem(DRAFT_STORAGE_KEY, JSON.stringify(payload));
    } catch (_err) {
      // Ignore restricted storage errors
    }
  }

  function clearDraft() {
    try {
      if (typeof sessionStorage !== 'undefined') {
        sessionStorage.removeItem(DRAFT_STORAGE_KEY);
      }
    } catch (_err) {
      // Ignore storage errors
    }
  }

  function collectDiagnosticContext() {
    const appState = getAppState();
    const loc = getLocale();
    const ctx = {
      locale: loc,
      viewport: `${window.innerWidth || 0}x${window.innerHeight || 0}`,
      page_path: (window.location && window.location.pathname) || '/'
    };

    if (appState.activeMobileTab) {
      ctx.active_tab = String(appState.activeMobileTab);
    }
    if (appState.searchDirection === 'ONE_WAY_SEARCH') {
      ctx.date_mode = 'ONE_WAY_SEARCH';
    } else if (appState.dateSelectionMode) {
      ctx.date_mode = String(appState.dateSelectionMode);
    }
    if (appState.airlineSelectionMode) {
      ctx.airline_mode = String(appState.airlineSelectionMode);
    }

    let dests = [];
    try {
      if (window.FVP_BRIDGE && typeof window.FVP_BRIDGE.getSelectedDestinationCodes === 'function') {
        const codes = window.FVP_BRIDGE.getSelectedDestinationCodes();
        if (Array.isArray(codes) && codes.length > 0) {
          dests = codes;
        }
      }
    } catch (_err) {
      // Ignore
    }
    if (dests.length === 0 && Array.isArray(appState.selectedDestinations) && appState.selectedDestinations.length > 0) {
      dests = appState.selectedDestinations;
    }
    if (dests.length > 0) {
      ctx.destinations = dests.slice(0, 8).join(', ');
    }

    const holidaySelect = document.getElementById('select-direct-holiday');
    if (holidaySelect && holidaySelect.value) {
      ctx.holiday_code = String(holidaySelect.value);
    }
    const yearSelect = document.getElementById('select-direct-year');
    if (yearSelect && yearSelect.value) {
      const yr = parseInt(yearSelect.value, 10);
      if (!Number.isNaN(yr)) ctx.target_year = yr;
    }
    if (Array.isArray(appState.selectedCabins) && appState.selectedCabins.length > 0) {
      ctx.cabin_filter = appState.selectedCabins.join(', ');
    }

    const adultsEl = document.getElementById('prof-adults-count');
    const childrenWrap = document.getElementById('children-list-container');
    if (adultsEl) {
      const adults = parseInt(adultsEl.value, 10) || 0;
      const kids = childrenWrap ? childrenWrap.querySelectorAll('.child-row, [data-child-row]').length : 0;
      if (adults + kids > 0) {
        ctx.pax_count = adults + kids;
      }
    }

    if (Array.isArray(appState.visibleRenderableProposals)) {
      ctx.results_count = appState.visibleRenderableProposals.length;
    }
    return ctx;
  }

  function formatContextPreview(ctx) {
    return Object.keys(ctx)
      .map((k) => `${k}: ${ctx[k]}`)
      .join('\n');
  }

  function buildClientFallbackUrls(category, message) {
    const tagMap = { bug: 'BUG', idea: 'IDEA', general: 'FEEDBACK' };
    const tag = tagMap[category] || 'FEEDBACK';
    const subject = `[breezyflights][${tag}] Feedback`;
    const body = String(message || '').slice(0, 1500);
    const gmailParams = new URLSearchParams({
      view: 'cm',
      fs: '1',
      to: DEFAULT_RECIPIENT,
      su: subject,
      body
    });
    const mailtoUrl =
      `mailto:${DEFAULT_RECIPIENT}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;
    return {
      gmail: `https://mail.google.com/mail/?${gmailParams.toString()}`,
      mailto: mailtoUrl
    };
  }

  function estimateDataUrlBytes(dataUrl) {
    const commaIdx = dataUrl.indexOf(',');
    if (commaIdx === -1) return 0;
    const b64Len = dataUrl.length - commaIdx - 1;
    return Math.floor((b64Len * 3) / 4);
  }

  function compressImageFile(file) {
    return new Promise((resolve, reject) => {
      if (!file || !SUPPORTED_IMAGE_TYPES.has(String(file.type || '').toLowerCase())) {
        reject(new Error('BAD_TYPE'));
        return;
      }
      if (file.size > MAX_RAW_UPLOAD_BYTES) {
        reject(new Error('TOO_BIG'));
        return;
      }
      const reader = new FileReader();
      reader.onerror = () => reject(new Error('READ_ERR'));
      reader.onload = () => {
        const originalDataUrl = String(reader.result || '');
        const rawName = String(file.name || 'screenshot.png');

        // Small files that already fit comfortably can pass through canvas compression cleanly
        const img = new Image();
        img.onerror = () => {
          // Fallback for minimal/synthetic images if Image decode fails in headless browser
          if (originalDataUrl.length <= MAX_ENCODED_DATA_URL_CHARS) {
            resolve({
              dataUrl: originalDataUrl,
              filename: rawName,
              sizeBytes: estimateDataUrlBytes(originalDataUrl)
            });
          } else {
            reject(new Error('READ_ERR'));
          }
        };
        img.onload = () => {
          try {
            let w = img.naturalWidth || img.width || 1;
            let h = img.naturalHeight || img.height || 1;
            const scale = Math.min(1, MAX_IMAGE_DIM / Math.max(w, h));
            w = Math.max(1, Math.round(w * scale));
            h = Math.max(1, Math.round(h * scale));

            const canvas = document.createElement('canvas');
            canvas.width = w;
            canvas.height = h;
            const ctx = canvas.getContext('2d');
            if (!ctx) {
              if (originalDataUrl.length <= MAX_ENCODED_DATA_URL_CHARS) {
                resolve({
                  dataUrl: originalDataUrl,
                  filename: rawName,
                  sizeBytes: estimateDataUrlBytes(originalDataUrl)
                });
              } else {
                reject(new Error('TOO_BIG'));
              }
              return;
            }
            ctx.fillStyle = '#FFFFFF';
            ctx.fillRect(0, 0, w, h);
            ctx.drawImage(img, 0, 0, w, h);

            let compressed = canvas.toDataURL('image/jpeg', 0.82);
            let outName = rawName.replace(/\.[^.]+$/, '') + '.jpg';
            if (compressed.length > MAX_ENCODED_DATA_URL_CHARS) {
              compressed = canvas.toDataURL('image/jpeg', 0.65);
            }
            // Keep original if smaller and already valid
            if (originalDataUrl.length < compressed.length && originalDataUrl.length <= MAX_ENCODED_DATA_URL_CHARS) {
              compressed = originalDataUrl;
              outName = rawName;
            }
            if (compressed.length > MAX_ENCODED_DATA_URL_CHARS) {
              reject(new Error('TOO_BIG'));
              return;
            }
            resolve({
              dataUrl: compressed,
              filename: outName,
              sizeBytes: estimateDataUrlBytes(compressed)
            });
          } catch (_err) {
            if (originalDataUrl.length <= MAX_ENCODED_DATA_URL_CHARS) {
              resolve({
                dataUrl: originalDataUrl,
                filename: rawName,
                sizeBytes: estimateDataUrlBytes(originalDataUrl)
              });
            } else {
              reject(new Error('READ_ERR'));
            }
          }
        };
        img.src = originalDataUrl;
      };
      reader.readAsDataURL(file);
    });
  }

  const fbState = {
    initialized: false,
    category: 'bug',
    message: '',
    replyEmail: '',
    replyEmailTouched: false,
    includeContext: true,
    contextTouched: false,
    contextExpanded: false,
    screenshot: null, // { dataUrl, filename, sizeBytes }
    screenshotErrorKey: null,
    sending: false,
    status: 'idle', // 'idle' | 'success' | 'error'
    refCode: '',
    errorTitle: '',
    errorBody: '',
    fallbackGmailUrl: '',
    fallbackMailtoUrl: '',
    lastOpenerEl: null,
    suppressNextFocusRestore: false,
    el: {}
  };

  function hydrateDraftOnce() {
    const draft = readDraft();
    if (!draft) return;
    if (draft.category === 'bug' || draft.category === 'idea' || draft.category === 'general') {
      fbState.category = draft.category;
      fbState.includeContext = fbState.category === 'bug';
    }
    if (typeof draft.message === 'string') {
      fbState.message = draft.message.slice(0, MAX_MESSAGE_LEN);
    }
    if (draft.replyEmailTouched && typeof draft.replyEmail === 'string') {
      fbState.replyEmail = draft.replyEmail;
      fbState.replyEmailTouched = true;
    }
  }

  function isElementFocusable(el) {
    if (!el || !el.isConnected || typeof el.focus !== 'function') return false;
    if (el.closest('[hidden]')) return false;
    try {
      const style = window.getComputedStyle(el);
      if (style.display === 'none' || style.visibility === 'hidden') return false;
    } catch (_err) {
      // Ignore
    }
    return true;
  }

  function syncEmailFromAuthIfUntouched() {
    if (fbState.replyEmailTouched) return;
    const signedIn = getSignedInEmail();
    fbState.replyEmail = signedIn;
  }

  function renderAll() {
    if (!fbState.initialized) return;
    const loc = getLocale();
    const copy = COPY[loc];
    const el = fbState.el;

    // Entry trigger labels (strict HE/EN — zero Hebrew in EN mode)
    if (el.desktopMenuLabel) el.desktopMenuLabel.textContent = copy.entryLabel;
    if (el.mobileMoreLabel) el.mobileMoreLabel.textContent = copy.entryLabel;
    if (el.footerBtn) el.footerBtn.textContent = copy.entryLabel;

    // Dialog header
    if (el.eyebrow) el.eyebrow.textContent = copy.eyebrow;
    if (el.dialogTitle) el.dialogTitle.textContent = copy.dialogTitle;
    if (el.dialogSub) el.dialogSub.textContent = copy.dialogSub;
    if (el.dialogClose) el.dialogClose.setAttribute('aria-label', copy.closeLabel);

    // Toggle form vs success view
    const isSuccess = fbState.status === 'success';
    if (el.form) el.form.hidden = isSuccess;
    if (el.stickyFooter) el.stickyFooter.hidden = isSuccess;
    if (el.successView) el.successView.hidden = !isSuccess;
    if (el.successBadge) el.successBadge.textContent = `✓ ${copy.successBadge}`;
    if (el.successTitle) el.successTitle.textContent = copy.successTitle;
    if (el.successBody) el.successBody.textContent = copy.successBody;
    if (el.refLabel) el.refLabel.textContent = `${copy.refLabel}:`;
    if (el.refCode) el.refCode.textContent = fbState.refCode ? `#${fbState.refCode}` : '';
    if (el.newNoteBtn) el.newNoteBtn.textContent = copy.newNoteBtn;
    if (el.successCloseBtn) el.successCloseBtn.textContent = copy.closeLabel;

    if (isSuccess) {
      return;
    }

    // Category buttons
    if (el.catLabel) el.catLabel.textContent = copy.catLabel;
    ['bug', 'idea', 'general'].forEach((key) => {
      const btn = el.catBtns && el.catBtns[key];
      if (!btn) return;
      const isAct = fbState.category === key;
      btn.classList.toggle('is-active', isAct);
      btn.setAttribute('aria-pressed', isAct ? 'true' : 'false');
      const iconSpan = btn.querySelector('.fb-cat-icon');
      const textSpan = btn.querySelector('.fb-cat-text');
      if (iconSpan) iconSpan.textContent = copy.cats[key].icon;
      if (textSpan) textSpan.textContent = copy.cats[key].label;
    });

    // Message field
    if (el.msgLabelText) el.msgLabelText.textContent = copy.msgLabel;
    if (el.msgReqTag) el.msgReqTag.textContent = `(${copy.requiredTag})`;
    if (el.textarea) {
      el.textarea.setAttribute('placeholder', copy.placeholders[fbState.category] || copy.placeholders.general);
      if (el.textarea.value !== fbState.message) {
        el.textarea.value = fbState.message;
      }
    }
    if (el.charCounter) {
      const len = fbState.message.length;
      if (len >= 1800) {
        el.charCounter.textContent = `${len}/${MAX_MESSAGE_LEN}`;
        el.charCounter.hidden = false;
      } else {
        el.charCounter.hidden = true;
      }
    }

    // Screenshot area
    if (el.screenshotPickerLabel) el.screenshotPickerLabel.textContent = copy.attachBtn;
    if (el.screenshotPickerHint) el.screenshotPickerHint.textContent = copy.attachHint;
    if (el.screenshotRemoveBtn) el.screenshotRemoveBtn.textContent = copy.removeBtn;
    const hasShot = Boolean(fbState.screenshot);
    if (el.screenshotPicker) el.screenshotPicker.hidden = hasShot;
    if (el.screenshotPreview) el.screenshotPreview.hidden = !hasShot;
    if (hasShot && fbState.screenshot) {
      if (el.screenshotThumb && el.screenshotThumb.src !== fbState.screenshot.dataUrl) {
        el.screenshotThumb.src = fbState.screenshot.dataUrl;
      }
      if (el.screenshotName) el.screenshotName.textContent = fbState.screenshot.filename;
      if (el.screenshotSize) {
        const kb = Math.max(1, Math.round(fbState.screenshot.sizeBytes / 1024));
        el.screenshotSize.textContent = `✓ ${kb} KB · ${copy.attachedMetaPrefix}`;
      }
    } else {
      if (el.screenshotThumb) el.screenshotThumb.removeAttribute('src');
      if (el.screenshotName) el.screenshotName.textContent = '';
      if (el.screenshotSize) el.screenshotSize.textContent = '';
    }
    if (el.screenshotError) {
      if (fbState.screenshotErrorKey && copy[fbState.screenshotErrorKey]) {
        el.screenshotError.textContent = copy[fbState.screenshotErrorKey];
        el.screenshotError.hidden = false;
      } else {
        el.screenshotError.textContent = '';
        el.screenshotError.hidden = true;
      }
    }

    // Email field
    syncEmailFromAuthIfUntouched();
    if (el.emailLabelText) el.emailLabelText.textContent = copy.emailLabel;
    if (el.emailOptTag) el.emailOptTag.textContent = `(${copy.optionalTag})`;
    if (el.emailInput) {
      el.emailInput.setAttribute('placeholder', copy.emailPlaceholder);
      if (el.emailInput.value !== fbState.replyEmail) {
        el.emailInput.value = fbState.replyEmail;
      }
    }
    const signedInEmail = getSignedInEmail();
    if (el.authEmailNote) {
      if (signedInEmail && fbState.replyEmail === signedInEmail) {
        el.authEmailNote.textContent = `🔒 ${copy.authEmailNotePrefix}${signedInEmail} ${copy.authEmailNoteSuffix}`;
        el.authEmailNote.hidden = false;
      } else {
        el.authEmailNote.hidden = true;
      }
    }

    // Diagnostic context box
    if (el.contextCheck) el.contextCheck.checked = fbState.includeContext;
    if (el.contextLabelText) el.contextLabelText.textContent = copy.contextLabel;
    if (el.contextToggle) {
      el.contextToggle.textContent = fbState.contextExpanded
        ? copy.contextToggleHide
        : copy.contextToggleShow;
      el.contextToggle.setAttribute('aria-expanded', fbState.contextExpanded ? 'true' : 'false');
    }
    if (el.contextPreview) {
      el.contextPreview.hidden = !fbState.contextExpanded;
      if (fbState.contextExpanded) {
        el.contextPreview.textContent = formatContextPreview(collectDiagnosticContext());
      }
    }

    // Error banner
    const hasError = fbState.status === 'error' && Boolean(fbState.errorTitle || fbState.errorBody);
    if (el.errorBanner) el.errorBanner.hidden = !hasError;
    if (hasError) {
      if (el.errorTitle) el.errorTitle.textContent = fbState.errorTitle;
      if (el.errorBody) el.errorBody.textContent = fbState.errorBody;
      const showFallback = Boolean(fbState.fallbackGmailUrl || fbState.fallbackMailtoUrl);
      if (el.errorActions) el.errorActions.hidden = !showFallback;
      if (el.gmailFallbackLink) {
        el.gmailFallbackLink.textContent = copy.gmailFallbackBtn;
        el.gmailFallbackLink.href = fbState.fallbackGmailUrl || '#';
        el.gmailFallbackLink.hidden = !fbState.fallbackGmailUrl;
      }
      if (el.mailtoFallbackLink) {
        el.mailtoFallbackLink.textContent = copy.mailtoFallbackBtn;
        el.mailtoFallbackLink.href = fbState.fallbackMailtoUrl || '#';
        el.mailtoFallbackLink.hidden = !fbState.fallbackMailtoUrl;
      }
    }

    // Footer actions
    if (el.draftHint) el.draftHint.textContent = copy.draftHint;
    if (el.cancelBtn) el.cancelBtn.textContent = copy.cancelBtn;
    syncSubmitButtonState();
  }

  function syncSubmitButtonState() {
    const el = fbState.el;
    if (!el.submitBtn) return;
    const copy = COPY[getLocale()];
    const canSubmit = !fbState.sending && fbState.message.trim().length >= MIN_MESSAGE_LEN;
    el.submitBtn.disabled = !canSubmit;
    el.submitBtn.textContent = '';
    if (fbState.sending) {
      const spin = document.createElement('span');
      spin.className = 'fb-spinner';
      spin.setAttribute('aria-hidden', 'true');
      el.submitBtn.appendChild(spin);
      const txt = document.createElement('span');
      txt.textContent = copy.sendingBtn;
      el.submitBtn.appendChild(txt);
    } else {
      el.submitBtn.textContent = copy.sendBtn;
    }
  }

  function setError(title, body, fallbackGmailUrl, fallbackMailtoUrl) {
    fbState.status = 'error';
    fbState.errorTitle = title || '';
    fbState.errorBody = body || '';
    fbState.fallbackGmailUrl = fallbackGmailUrl || '';
    fbState.fallbackMailtoUrl = fallbackMailtoUrl || '';
    renderAll();
  }

  function clearError() {
    if (fbState.status === 'error') {
      fbState.status = 'idle';
      fbState.errorTitle = '';
      fbState.errorBody = '';
      fbState.fallbackGmailUrl = '';
      fbState.fallbackMailtoUrl = '';
    }
  }

  async function handleImageFile(file) {
    fbState.screenshotErrorKey = null;
    try {
      const result = await compressImageFile(file);
      fbState.screenshot = result;
      clearError();
      renderAll();
    } catch (err) {
      const code = err && err.message ? err.message : 'READ_ERR';
      if (code === 'BAD_TYPE') fbState.screenshotErrorKey = 'errBadImageType';
      else if (code === 'TOO_BIG') fbState.screenshotErrorKey = 'errImageTooBig';
      else fbState.screenshotErrorKey = 'errImageRead';
      renderAll();
    }
  }

  async function handleSubmit(ev) {
    if (ev) ev.preventDefault();
    if (fbState.sending) return;

    const loc = getLocale();
    const copy = COPY[loc];
    const trimmedMsg = fbState.message.trim();
    if (trimmedMsg.length < MIN_MESSAGE_LEN) {
      setError(copy.errShortMsg, '', '', '');
      if (fbState.el.textarea) fbState.el.textarea.focus();
      return;
    }

    const trimmedEmail = fbState.replyEmail.trim();
    if (trimmedEmail && !/^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(trimmedEmail)) {
      setError(copy.errInvalidEmail, '', '', '');
      if (fbState.el.emailInput) fbState.el.emailInput.focus();
      return;
    }

    clearError();
    fbState.sending = true;
    renderAll();

    const payload = {
      category: fbState.category,
      message: trimmedMsg,
      reply_email: trimmedEmail,
      locale: loc,
      include_context: fbState.includeContext,
      context: fbState.includeContext ? collectDiagnosticContext() : {},
      website: fbState.el.hpInput ? fbState.el.hpInput.value : ''
    };
    if (fbState.screenshot) {
      payload.screenshot = {
        data_url: fbState.screenshot.dataUrl,
        filename: fbState.screenshot.filename
      };
    }

    const headers = { 'Content-Type': 'application/json' };
    const csrf = getCsrfToken();
    if (csrf) {
      headers['X-CSRF-Token'] = csrf;
    }

    try {
      const res = await fetch(API_ENDPOINT, {
        method: 'POST',
        credentials: 'same-origin',
        headers,
        body: JSON.stringify(payload)
      });
      let data = {};
      try {
        data = await res.json();
      } catch (_parseErr) {
        data = {};
      }

      if (res.ok && data && data.ok) {
        fbState.sending = false;
        fbState.status = 'success';
        fbState.refCode = String(data.ref_code || 'BF-OK');
        fbState.message = '';
        fbState.screenshot = null;
        fbState.screenshotErrorKey = null;
        if (fbState.el.fileInput) fbState.el.fileInput.value = '';
        clearDraft();
        renderAll();
        if (fbState.el.successCloseBtn) fbState.el.successCloseBtn.focus();
        return;
      }

      fbState.sending = false;
      const clientFallback = buildClientFallbackUrls(fbState.category, trimmedMsg);
      const gmUrl = (data && data.fallback_gmail_compose_url) || clientFallback.gmail;
      const mtUrl = (data && data.fallback_mailto_url) || clientFallback.mailto;

      if (res.status === 429) {
        setError(copy.errRateLimitTitle, copy.errRateLimitBody, gmUrl, mtUrl);
      } else if (res.status === 422 && data && data.error_code === 'invalid_reply_email') {
        setError(copy.errInvalidEmail, '', '', '');
      } else if (res.status === 422 && data && data.error_code === 'message_too_short') {
        setError(copy.errShortMsg, '', '', '');
      } else if (res.status === 413 || (data && data.error_code === 'screenshot_too_large')) {
        setError(copy.errImageTooBig, '', '', '');
      } else {
        setError(copy.errServerTitle, copy.errServerBody, gmUrl, mtUrl);
      }
    } catch (_networkErr) {
      fbState.sending = false;
      const clientFallback = buildClientFallbackUrls(fbState.category, trimmedMsg);
      setError(copy.errServerTitle, copy.errServerBody, clientFallback.gmail, clientFallback.mailto);
    }
  }

  function resetForNewNote() {
    fbState.status = 'idle';
    fbState.refCode = '';
    fbState.message = '';
    fbState.screenshot = null;
    fbState.screenshotErrorKey = null;
    fbState.contextExpanded = false;
    clearError();
    if (fbState.el.fileInput) fbState.el.fileInput.value = '';
    renderAll();
    if (fbState.el.textarea) fbState.el.textarea.focus();
  }

  function openDialog(openerEl, opts) {
    const dialog = fbState.el.dialog;
    if (!dialog) return;

    const options = opts && typeof opts === 'object' ? opts : {};
    if (options.category === 'bug' || options.category === 'idea' || options.category === 'general') {
      fbState.category = options.category;
      if (!fbState.contextTouched) {
        fbState.includeContext = fbState.category === 'bug';
      }
    }

    const desktopMenu = document.getElementById('desktop-menu-dropdown');
    if (openerEl && desktopMenu && desktopMenu.contains(openerEl)) {
      if (window.FVP_BRIDGE && typeof window.FVP_BRIDGE.setDesktopMenuOpen === 'function') {
        window.FVP_BRIDGE.setDesktopMenuOpen(false);
      }
      fbState.lastOpenerEl = document.getElementById('btn-desktop-menu');
    } else {
      const mobileMoreSheet = document.getElementById('mobile-more-sheet');
      if (openerEl && mobileMoreSheet && mobileMoreSheet.contains(openerEl)) {
        if (window.FVP_BRIDGE && typeof window.FVP_BRIDGE.setMobileMoreOpen === 'function') {
          window.FVP_BRIDGE.setMobileMoreOpen(false);
        }
        fbState.lastOpenerEl = document.getElementById('btn-mobile-dock-more');
      } else if (openerEl && typeof openerEl.focus === 'function') {
        fbState.lastOpenerEl = openerEl;
      } else {
        fbState.lastOpenerEl = fbState.el.footerBtn || document.getElementById('btn-desktop-menu');
      }
    }

    if (fbState.status === 'success') {
      fbState.status = 'idle';
      fbState.refCode = '';
    }
    syncEmailFromAuthIfUntouched();
    renderAll();

    if (!dialog.open) {
      if (typeof dialog.showModal === 'function') {
        dialog.showModal();
      } else {
        dialog.setAttribute('open', '');
      }
    }
    if (fbState.el.textarea && !fbState.el.form.hidden) {
      fbState.el.textarea.focus();
    }
  }

  function closeDialog(opts) {
    const dialog = fbState.el.dialog;
    if (!dialog || !dialog.open) return;
    fbState.suppressNextFocusRestore = Boolean(opts && opts.suppressFocusRestore);
    if (typeof dialog.close === 'function') {
      dialog.close();
    } else {
      dialog.removeAttribute('open');
    }
  }

  function mountEntryPoints() {
    // 1. Desktop ☰ dropdown menu (keeps top header bar width untouched)
    const desktopDropdown = document.getElementById('desktop-menu-dropdown');
    if (desktopDropdown && !document.getElementById('btn-menu-feedback')) {
      const divider = document.createElement('div');
      divider.className = 'fb-menu-divider';
      divider.setAttribute('role', 'separator');
      desktopDropdown.appendChild(divider);

      const btn = document.createElement('button');
      btn.type = 'button';
      btn.id = 'btn-menu-feedback';
      btn.className = 'desktop-menu-item';
      btn.setAttribute('role', 'menuitem');
      btn.setAttribute('aria-haspopup', 'dialog');
      btn.setAttribute('aria-controls', 'feedback-dialog');

      const icon = document.createElement('span');
      icon.setAttribute('aria-hidden', 'true');
      icon.textContent = '💬';
      btn.appendChild(icon);

      const lbl = document.createElement('span');
      lbl.id = 'label-menu-feedback';
      btn.appendChild(lbl);

      btn.addEventListener('click', () => openDialog(btn));
      desktopDropdown.appendChild(btn);

      fbState.el.desktopMenuBtn = btn;
      fbState.el.desktopMenuLabel = lbl;
    }

    // 2. Mobile "More" bottom sheet
    const mobileMoreList = document.querySelector('#mobile-more-sheet .mobile-more-list');
    if (mobileMoreList && !document.getElementById('btn-mobile-more-feedback')) {
      const moreBtn = document.createElement('button');
      moreBtn.type = 'button';
      moreBtn.id = 'btn-mobile-more-feedback';
      moreBtn.className = 'mobile-more-item fb-mobile-more-item';
      moreBtn.setAttribute('aria-haspopup', 'dialog');
      moreBtn.setAttribute('aria-controls', 'feedback-dialog');

      const icon = document.createElement('span');
      icon.className = 'mobile-more-icon';
      icon.setAttribute('aria-hidden', 'true');
      icon.textContent = '💬';
      moreBtn.appendChild(icon);

      const lbl = document.createElement('span');
      lbl.className = 'mobile-more-label';
      lbl.id = 'label-mobile-more-feedback';
      moreBtn.appendChild(lbl);

      moreBtn.addEventListener('click', () => openDialog(moreBtn));
      mobileMoreList.appendChild(moreBtn);

      fbState.el.mobileMoreBtn = moreBtn;
      fbState.el.mobileMoreLabel = lbl;
    }

    // 3. Site footer link next to About & Privacy
    const footerLinks = document.querySelector('#site-footer .site-footer-links');
    if (footerLinks && !document.getElementById('btn-footer-feedback')) {
      const sep = document.createElement('span');
      sep.className = 'fb-footer-sep';
      sep.setAttribute('aria-hidden', 'true');
      sep.textContent = '·';
      footerLinks.appendChild(sep);

      const fBtn = document.createElement('button');
      fBtn.type = 'button';
      fBtn.id = 'btn-footer-feedback';
      fBtn.className = 'site-footer-link fb-footer-trigger';
      fBtn.setAttribute('aria-haspopup', 'dialog');
      fBtn.setAttribute('aria-controls', 'feedback-dialog');
      fBtn.addEventListener('click', () => openDialog(fBtn));
      footerLinks.appendChild(fBtn);

      fbState.el.footerBtn = fBtn;
    }
  }

  function mountDialog() {
    if (document.getElementById('feedback-dialog')) return;

    const dialog = document.createElement('dialog');
    dialog.id = 'feedback-dialog';
    dialog.className = 'fb-dialog';
    dialog.setAttribute('aria-labelledby', 'feedback-dialog-title');

    const surface = document.createElement('div');
    surface.className = 'fb-dialog-surface';

    // Header band
    const header = document.createElement('div');
    header.className = 'fb-dialog-header';

    const handle = document.createElement('div');
    handle.className = 'fb-sheet-handle';
    handle.setAttribute('aria-hidden', 'true');
    header.appendChild(handle);

    const headerRow = document.createElement('div');
    headerRow.className = 'fb-header-row';

    const headerText = document.createElement('div');
    headerText.className = 'fb-header-text';

    const eyebrow = document.createElement('span');
    eyebrow.className = 'fb-eyebrow';
    eyebrow.setAttribute('dir', 'ltr');
    headerText.appendChild(eyebrow);

    const title = document.createElement('h2');
    title.id = 'feedback-dialog-title';
    title.className = 'fb-dialog-title';
    headerText.appendChild(title);

    const sub = document.createElement('p');
    sub.className = 'fb-dialog-subtitle';
    headerText.appendChild(sub);

    const closeBtn = document.createElement('button');
    closeBtn.type = 'button';
    closeBtn.id = 'btn-feedback-close';
    closeBtn.className = 'fb-dialog-close';
    closeBtn.textContent = '✕';
    closeBtn.addEventListener('click', () => closeDialog());

    headerRow.appendChild(headerText);
    headerRow.appendChild(closeBtn);
    header.appendChild(headerRow);
    surface.appendChild(header);

    // Body
    const body = document.createElement('div');
    body.className = 'fb-dialog-body';

    // Form
    const form = document.createElement('form');
    form.id = 'feedback-form';
    form.className = 'fb-form';
    form.noValidate = true;
    form.addEventListener('submit', handleSubmit);

    // Honeypot input (hidden from humans & assistive tech)
    const hpInput = document.createElement('input');
    hpInput.type = 'text';
    hpInput.name = 'website';
    hpInput.className = 'fb-hp-field';
    hpInput.tabIndex = -1;
    hpInput.autocomplete = 'off';
    hpInput.setAttribute('aria-hidden', 'true');
    form.appendChild(hpInput);

    // Error banner
    const errorBanner = document.createElement('div');
    errorBanner.id = 'feedback-error-banner';
    errorBanner.className = 'fb-error-banner';
    errorBanner.setAttribute('role', 'alert');
    errorBanner.hidden = true;

    const errorTitle = document.createElement('p');
    errorTitle.className = 'fb-error-title';
    errorBanner.appendChild(errorTitle);

    const errorBody = document.createElement('p');
    errorBody.className = 'fb-error-body';
    errorBanner.appendChild(errorBody);

    const errorActions = document.createElement('div');
    errorActions.className = 'fb-error-actions';
    errorActions.hidden = true;

    const gmailLink = document.createElement('a');
    gmailLink.id = 'feedback-fallback-gmail';
    gmailLink.className = 'fb-fallback-link';
    gmailLink.target = '_blank';
    gmailLink.rel = 'noopener noreferrer';
    errorActions.appendChild(gmailLink);

    const mailtoLink = document.createElement('a');
    mailtoLink.id = 'feedback-fallback-mailto';
    mailtoLink.className = 'fb-fallback-link';
    errorActions.appendChild(mailtoLink);

    errorBanner.appendChild(errorActions);
    form.appendChild(errorBanner);

    // Category selector
    const catGroupWrap = document.createElement('div');
    catGroupWrap.className = 'fb-field-group';

    const catLabel = document.createElement('span');
    catLabel.id = 'feedback-cat-label';
    catLabel.className = 'fb-label';
    catGroupWrap.appendChild(catLabel);

    const catRow = document.createElement('div');
    catRow.className = 'fb-category-group';
    catRow.setAttribute('role', 'group');
    catRow.setAttribute('aria-labelledby', 'feedback-cat-label');

    const catBtns = {};
    ['bug', 'idea', 'general'].forEach((key) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.id = `btn-feedback-cat-${key}`;
      btn.className = 'fb-cat-btn';
      btn.setAttribute('data-fb-category', key);

      const iconSpan = document.createElement('span');
      iconSpan.className = 'fb-cat-icon';
      iconSpan.setAttribute('aria-hidden', 'true');
      btn.appendChild(iconSpan);

      const textSpan = document.createElement('span');
      textSpan.className = 'fb-cat-text';
      btn.appendChild(textSpan);

      btn.addEventListener('click', () => {
        fbState.category = key;
        if (!fbState.contextTouched) {
          fbState.includeContext = key === 'bug';
        }
        writeDraft();
        renderAll();
      });
      catBtns[key] = btn;
      catRow.appendChild(btn);
    });
    catGroupWrap.appendChild(catRow);
    form.appendChild(catGroupWrap);

    // Message textarea
    const msgGroup = document.createElement('div');
    msgGroup.className = 'fb-field-group';

    const msgLabelRow = document.createElement('div');
    msgLabelRow.className = 'fb-label-row';

    const msgLabel = document.createElement('label');
    msgLabel.className = 'fb-label';
    msgLabel.htmlFor = 'feedback-message-input';

    const msgLabelText = document.createElement('span');
    msgLabel.appendChild(msgLabelText);

    const msgReqTag = document.createElement('span');
    msgReqTag.className = 'fb-label-req';
    msgLabel.appendChild(msgReqTag);
    msgLabelRow.appendChild(msgLabel);

    const charCounter = document.createElement('span');
    charCounter.className = 'fb-char-counter';
    charCounter.setAttribute('dir', 'ltr');
    charCounter.hidden = true;
    msgLabelRow.appendChild(charCounter);

    msgGroup.appendChild(msgLabelRow);

    const textarea = document.createElement('textarea');
    textarea.id = 'feedback-message-input';
    textarea.className = 'fb-textarea';
    textarea.rows = 4;
    textarea.maxLength = MAX_MESSAGE_LEN;
    textarea.required = true;
    textarea.addEventListener('input', () => {
      fbState.message = textarea.value.slice(0, MAX_MESSAGE_LEN);
      if (fbState.status === 'error' && fbState.message.trim().length >= MIN_MESSAGE_LEN) {
        clearError();
        if (fbState.el.errorBanner) fbState.el.errorBanner.hidden = true;
      }
      writeDraft();
      if (fbState.message.length >= 1800) {
        charCounter.textContent = `${fbState.message.length}/${MAX_MESSAGE_LEN}`;
        charCounter.hidden = false;
      } else {
        charCounter.hidden = true;
      }
      syncSubmitButtonState();
    });
    msgGroup.appendChild(textarea);
    form.appendChild(msgGroup);

    // Optional screenshot attach + preview
    const shotGroup = document.createElement('div');
    shotGroup.className = 'fb-field-group';

    const fileInput = document.createElement('input');
    fileInput.type = 'file';
    fileInput.id = 'feedback-screenshot-input';
    fileInput.className = 'fb-screenshot-file-input';
    fileInput.accept = 'image/png,image/jpeg,image/webp';
    fileInput.addEventListener('change', () => {
      const f = fileInput.files && fileInput.files[0];
      if (f) handleImageFile(f);
    });
    shotGroup.appendChild(fileInput);

    const shotPicker = document.createElement('button');
    shotPicker.type = 'button';
    shotPicker.id = 'btn-feedback-attach-screenshot';
    shotPicker.className = 'fb-screenshot-picker';
    shotPicker.addEventListener('click', () => fileInput.click());

    const shotPickerMain = document.createElement('span');
    shotPickerMain.className = 'fb-screenshot-picker-main';
    const shotIcon = document.createElement('span');
    shotIcon.setAttribute('aria-hidden', 'true');
    shotIcon.textContent = '📎';
    shotPickerMain.appendChild(shotIcon);
    const shotPickerLabel = document.createElement('span');
    shotPickerMain.appendChild(shotPickerLabel);
    shotPicker.appendChild(shotPickerMain);

    const shotPickerHint = document.createElement('span');
    shotPickerHint.className = 'fb-screenshot-picker-hint';
    shotPicker.appendChild(shotPickerHint);
    shotGroup.appendChild(shotPicker);

    const shotPreview = document.createElement('div');
    shotPreview.id = 'feedback-screenshot-preview';
    shotPreview.className = 'fb-screenshot-preview';
    shotPreview.hidden = true;

    const shotPreviewMain = document.createElement('div');
    shotPreviewMain.className = 'fb-screenshot-preview-main';

    const shotThumb = document.createElement('img');
    shotThumb.className = 'fb-screenshot-thumb';
    shotThumb.alt = '';
    shotPreviewMain.appendChild(shotThumb);

    const shotMeta = document.createElement('div');
    shotMeta.className = 'fb-screenshot-meta';

    const shotName = document.createElement('span');
    shotName.className = 'fb-screenshot-name';
    shotName.setAttribute('dir', 'ltr');
    shotMeta.appendChild(shotName);

    const shotSize = document.createElement('span');
    shotSize.className = 'fb-screenshot-size';
    shotMeta.appendChild(shotSize);

    shotPreviewMain.appendChild(shotMeta);
    shotPreview.appendChild(shotPreviewMain);

    const shotRemoveBtn = document.createElement('button');
    shotRemoveBtn.type = 'button';
    shotRemoveBtn.id = 'btn-feedback-remove-screenshot';
    shotRemoveBtn.className = 'fb-screenshot-remove';
    shotRemoveBtn.addEventListener('click', () => {
      fbState.screenshot = null;
      fbState.screenshotErrorKey = null;
      fileInput.value = '';
      renderAll();
    });
    shotPreview.appendChild(shotRemoveBtn);
    shotGroup.appendChild(shotPreview);

    const shotError = document.createElement('p');
    shotError.className = 'fb-screenshot-error';
    shotError.setAttribute('role', 'alert');
    shotError.hidden = true;
    shotGroup.appendChild(shotError);

    form.appendChild(shotGroup);

    // Optional reply email
    const emailGroup = document.createElement('div');
    emailGroup.className = 'fb-field-group';

    const emailLabel = document.createElement('label');
    emailLabel.className = 'fb-label';
    emailLabel.htmlFor = 'feedback-email-input';

    const emailLabelText = document.createElement('span');
    emailLabel.appendChild(emailLabelText);

    const emailOptTag = document.createElement('span');
    emailOptTag.className = 'fb-label-opt';
    emailLabel.appendChild(emailOptTag);
    emailGroup.appendChild(emailLabel);

    const emailInput = document.createElement('input');
    emailInput.type = 'email';
    emailInput.id = 'feedback-email-input';
    emailInput.className = 'fb-email-input';
    emailInput.setAttribute('dir', 'ltr');
    emailInput.autocomplete = 'email';
    emailInput.addEventListener('input', () => {
      fbState.replyEmail = emailInput.value;
      fbState.replyEmailTouched = true;
      writeDraft();
      const signedIn = getSignedInEmail();
      if (fbState.el.authEmailNote) {
        fbState.el.authEmailNote.hidden = !(signedIn && fbState.replyEmail === signedIn);
      }
    });
    emailGroup.appendChild(emailInput);

    const authEmailNote = document.createElement('p');
    authEmailNote.id = 'feedback-auth-email-note';
    authEmailNote.className = 'fb-auth-email-note';
    authEmailNote.hidden = true;
    emailGroup.appendChild(authEmailNote);

    form.appendChild(emailGroup);

    // Transparent diagnostic context box
    const ctxBox = document.createElement('div');
    ctxBox.className = 'fb-context-box';

    const ctxRow = document.createElement('div');
    ctxRow.className = 'fb-context-row';

    const ctxLabel = document.createElement('label');
    ctxLabel.className = 'fb-context-check-label';

    const ctxCheck = document.createElement('input');
    ctxCheck.type = 'checkbox';
    ctxCheck.id = 'feedback-include-context';
    ctxCheck.checked = fbState.includeContext;
    ctxCheck.addEventListener('change', () => {
      fbState.includeContext = Boolean(ctxCheck.checked);
      fbState.contextTouched = true;
    });
    ctxLabel.appendChild(ctxCheck);

    const ctxLabelText = document.createElement('span');
    ctxLabel.appendChild(ctxLabelText);
    ctxRow.appendChild(ctxLabel);

    const ctxToggle = document.createElement('button');
    ctxToggle.type = 'button';
    ctxToggle.id = 'btn-feedback-toggle-context';
    ctxToggle.className = 'fb-context-toggle';
    ctxToggle.setAttribute('aria-controls', 'feedback-context-preview');
    ctxToggle.addEventListener('click', () => {
      fbState.contextExpanded = !fbState.contextExpanded;
      renderAll();
    });
    ctxRow.appendChild(ctxToggle);
    ctxBox.appendChild(ctxRow);

    const ctxPreview = document.createElement('pre');
    ctxPreview.id = 'feedback-context-preview';
    ctxPreview.className = 'fb-context-preview';
    ctxPreview.hidden = true;
    ctxBox.appendChild(ctxPreview);

    form.appendChild(ctxBox);

    // Sticky Action Footer (always visible below scrollable form body)
    const stickyFooter = document.createElement('div');
    stickyFooter.className = 'fb-sticky-footer';

    const tearLine = document.createElement('div');
    tearLine.className = 'fb-tear-line';
    tearLine.setAttribute('aria-hidden', 'true');
    stickyFooter.appendChild(tearLine);

    const actionsRow = document.createElement('div');
    actionsRow.className = 'fb-actions-row';

    const draftHint = document.createElement('span');
    draftHint.className = 'fb-draft-hint';
    actionsRow.appendChild(draftHint);

    const actionsBtns = document.createElement('div');
    actionsBtns.className = 'fb-actions-btns';

    const cancelBtn = document.createElement('button');
    cancelBtn.type = 'button';
    cancelBtn.id = 'btn-feedback-cancel';
    cancelBtn.className = 'fb-btn-secondary';
    cancelBtn.addEventListener('click', () => closeDialog());
    actionsBtns.appendChild(cancelBtn);

    const submitBtn = document.createElement('button');
    submitBtn.type = 'submit';
    submitBtn.id = 'btn-feedback-submit';
    submitBtn.className = 'fb-btn-primary';
    submitBtn.setAttribute('form', 'feedback-form');
    actionsBtns.appendChild(submitBtn);

    actionsRow.appendChild(actionsBtns);
    stickyFooter.appendChild(actionsRow);
    body.appendChild(form);

    // Success Confirmation View
    const successView = document.createElement('div');
    successView.id = 'feedback-success-view';
    successView.className = 'fb-success-view';
    successView.hidden = true;

    const successBadge = document.createElement('div');
    successBadge.className = 'fb-success-stamp';
    successView.appendChild(successBadge);

    const successTitle = document.createElement('h3');
    successTitle.className = 'fb-success-title';
    successView.appendChild(successTitle);

    const successBody = document.createElement('p');
    successBody.className = 'fb-success-body';
    successView.appendChild(successBody);

    const refPill = document.createElement('div');
    refPill.className = 'fb-ref-pill';
    const refLabel = document.createElement('span');
    refPill.appendChild(refLabel);
    const refCode = document.createElement('span');
    refCode.id = 'feedback-ref-code';
    refCode.className = 'fb-ref-code';
    refCode.setAttribute('dir', 'ltr');
    refPill.appendChild(refCode);
    successView.appendChild(refPill);

    const successTear = document.createElement('div');
    successTear.className = 'fb-tear-line';
    successTear.style.inlineSize = '100%';
    successTear.setAttribute('aria-hidden', 'true');
    successView.appendChild(successTear);

    const successActions = document.createElement('div');
    successActions.className = 'fb-success-actions';

    const newNoteBtn = document.createElement('button');
    newNoteBtn.type = 'button';
    newNoteBtn.id = 'btn-feedback-new-note';
    newNoteBtn.className = 'fb-btn-secondary';
    newNoteBtn.addEventListener('click', resetForNewNote);
    successActions.appendChild(newNoteBtn);

    const successCloseBtn = document.createElement('button');
    successCloseBtn.type = 'button';
    successCloseBtn.id = 'btn-feedback-success-close';
    successCloseBtn.className = 'fb-btn-primary';
    successCloseBtn.addEventListener('click', () => closeDialog());
    successActions.appendChild(successCloseBtn);

    successView.appendChild(successActions);
    body.appendChild(successView);

    surface.appendChild(body);
    surface.appendChild(stickyFooter);
    dialog.appendChild(surface);

    // Support Ctrl+V image paste anywhere inside the open dialog
    dialog.addEventListener('paste', (ev) => {
      if (fbState.status === 'success') return;
      const items = ev.clipboardData && ev.clipboardData.items;
      if (!items) return;
      for (let i = 0; i < items.length; i += 1) {
        if (items[i].kind === 'file' && String(items[i].type || '').startsWith('image/')) {
          const pastedFile = items[i].getAsFile();
          if (pastedFile) {
            ev.preventDefault();
            handleImageFile(pastedFile);
            break;
          }
        }
      }
    });

    // Prevent Escape from leaking into app.js global overlay keydown listener
    dialog.addEventListener('keydown', (ev) => {
      if (ev.key === 'Escape') {
        ev.stopPropagation();
      }
    });

    // Backdrop click closes dialog (draft is preserved automatically!)
    dialog.addEventListener('click', (ev) => {
      if (ev.target === dialog) {
        closeDialog();
      }
    });

    // Clean focus restore on close
    dialog.addEventListener('close', () => {
      if (fbState.suppressNextFocusRestore) {
        fbState.suppressNextFocusRestore = false;
        return;
      }
      const candidates = [
        fbState.lastOpenerEl,
        fbState.el.footerBtn,
        document.getElementById('btn-desktop-menu'),
        document.getElementById('btn-mobile-dock-more')
      ];
      for (let i = 0; i < candidates.length; i += 1) {
        if (isElementFocusable(candidates[i])) {
          candidates[i].focus();
          break;
        }
      }
    });

    document.body.appendChild(dialog);

    Object.assign(fbState.el, {
      dialog,
      eyebrow,
      dialogTitle: title,
      dialogSub: sub,
      dialogClose: closeBtn,
      form,
      hpInput,
      errorBanner,
      errorTitle,
      errorBody,
      errorActions,
      gmailFallbackLink: gmailLink,
      mailtoFallbackLink: mailtoLink,
      catLabel,
      catBtns,
      msgLabelText,
      msgReqTag,
      charCounter,
      textarea,
      fileInput,
      screenshotPicker: shotPicker,
      screenshotPickerLabel: shotPickerLabel,
      screenshotPickerHint: shotPickerHint,
      screenshotPreview: shotPreview,
      screenshotThumb: shotThumb,
      screenshotName: shotName,
      screenshotSize: shotSize,
      screenshotRemoveBtn: shotRemoveBtn,
      screenshotError: shotError,
      emailLabelText,
      emailOptTag,
      emailInput,
      authEmailNote,
      contextCheck: ctxCheck,
      contextLabelText: ctxLabelText,
      contextToggle: ctxToggle,
      contextPreview: ctxPreview,
      draftHint,
      stickyFooter,
      cancelBtn,
      submitBtn,
      successView,
      successBadge,
      successTitle,
      successBody,
      refLabel,
      refCode,
      newNoteBtn,
      successCloseBtn
    });
  }

  function initFeedback() {
    if (fbState.initialized || typeof document === 'undefined' || !document.body) {
      return;
    }
    hydrateDraftOnce();
    mountEntryPoints();
    mountDialog();

    if (typeof MutationObserver !== 'undefined' && document.documentElement) {
      const observer = new MutationObserver(() => {
        renderAll();
      });
      observer.observe(document.documentElement, {
        attributes: true,
        attributeFilter: ['lang']
      });
    }

    fbState.initialized = true;
    renderAll();
  }

  if (typeof window !== 'undefined') {
    window.FVP_FEEDBACK = {
      open: (openerEl, opts) => openDialog(openerEl || null, opts || {}),
      close: (opts) => closeDialog(opts || {}),
      refresh: () => renderAll(),
      getState: () => ({
        initialized: fbState.initialized,
        open: Boolean(fbState.el.dialog && fbState.el.dialog.open),
        category: fbState.category,
        status: fbState.status,
        refCode: fbState.refCode,
        hasScreenshot: Boolean(fbState.screenshot),
        includeContext: fbState.includeContext
      })
    };
  }

  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', initFeedback);
    } else {
      initFeedback();
    }
  }
})();
