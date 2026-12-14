import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  SPA_FALLBACK_MESSAGE,
  contentTypeOf,
  isSpaFallbackResponse,
  looksLikeHtmlDocument,
  spaFallbackError
} from '../apiResponseGuard.js';

// ===============================================================================================
// THE PRODUCTION DEFECT, as DevTools recorded it: GET /minor-inspection/review answered
// 304 / text/html / ~549 B, because nginx's shared proxy location never named the
// /minor-inspection prefix and the request fell through to `try_files ... /index.html`.
//
// axios called that a success. These tests pin that it no longer is.
// ===============================================================================================

const INDEX_HTML =
  '<!doctype html><html lang="en"><head><meta charset="UTF-8"/>' +
  '<title>RDCMS Admin Dashboard</title><script type="module" src="/assets/index-abc.js"></script>' +
  '</head><body><div id="root"></div></body></html>';

test('the exact production response is rejected: 304, text/html, index.html body', () => {
  assert.equal(
    isSpaFallbackResponse({
      status: 304,
      contentType: 'text/html',
      data: INDEX_HTML,
      url: '/minor-inspection/review'
    }),
    true
  );
});

test('a 304 with NO body is still rejected on its content type alone', () => {
  // A 304 often carries nothing, so the body sniff cannot be the primary signal.
  assert.equal(
    isSpaFallbackResponse({ status: 304, contentType: 'text/html; charset=utf-8', data: '' }),
    true
  );
});

test('HTML sent without a content type is still caught by the body sniff', () => {
  assert.equal(isSpaFallbackResponse({ contentType: null, data: INDEX_HTML }), true);
  assert.equal(isSpaFallbackResponse({ data: '<html><head></head><body></body></html>' }), true);
});

test('a real JSON API response passes through untouched', () => {
  assert.equal(
    isSpaFallbackResponse({
      status: 200,
      contentType: 'application/json',
      data: { unavailable_reason: null, visits: [] },
      url: '/minor-inspection/review'
    }),
    false
  );
});

test('the real review payload shape passes', () => {
  const body = {
    unavailable_reason: null,
    visits: [
      {
        shed_visit_id: 60,
        loco_number: '43570',
        schedule_variant: 'IC',
        sections: [{ section_id: 8, section_name: 'M2-HR', checksheets: [] }]
      }
    ]
  };
  assert.equal(
    isSpaFallbackResponse({ status: 200, contentType: 'application/json', data: body }),
    false
  );
});

test('an empty-but-genuine JSON response is NOT mistaken for the fallback', () => {
  // This is the case the guard must not break: a real 200 that legitimately has no work.
  assert.equal(
    isSpaFallbackResponse({
      status: 200,
      contentType: 'application/json',
      data: { unavailable_reason: null, visits: [] }
    }),
    false
  );
});

test('a PDF download is left alone', () => {
  // The signed-section-document route returns a blob on purpose. Only text/html is rejected.
  assert.equal(
    isSpaFallbackResponse({ status: 200, contentType: 'application/pdf', data: 'binary-ish' }),
    false
  );
  assert.equal(
    isSpaFallbackResponse({ status: 200, contentType: 'application/octet-stream', data: 'x' }),
    false
  );
});

test('a JSON content type wins over a body that merely contains markup', () => {
  // A rejection reason or a checksheet value could legitimately contain angle brackets.
  assert.equal(
    isSpaFallbackResponse({
      contentType: 'application/json',
      data: '{"detail":"<head> gasket replaced"}'
    }),
    false
  );
});

test('a plain-text body is not treated as the SPA fallback', () => {
  assert.equal(isSpaFallbackResponse({ contentType: 'text/plain', data: 'OK' }), false);
});

// -----------------------------------------------------------------------------------------------
// looksLikeHtmlDocument
// -----------------------------------------------------------------------------------------------

test('recognises an HTML document however it opens', () => {
  assert.equal(looksLikeHtmlDocument('<!doctype html><html></html>'), true);
  assert.equal(looksLikeHtmlDocument('  \n  <!DOCTYPE HTML>'), true);
  assert.equal(looksLikeHtmlDocument('<html lang="en">'), true);
  assert.equal(looksLikeHtmlDocument(INDEX_HTML), true);
});

test('does not treat data as a document', () => {
  assert.equal(looksLikeHtmlDocument({ visits: [] }), false);
  assert.equal(looksLikeHtmlDocument('{"visits":[]}'), false);
  assert.equal(looksLikeHtmlDocument(''), false);
  assert.equal(looksLikeHtmlDocument(null), false);
  assert.equal(looksLikeHtmlDocument(undefined), false);
  assert.equal(looksLikeHtmlDocument(42), false);
});

// -----------------------------------------------------------------------------------------------
// Header reading and the error raised.
// -----------------------------------------------------------------------------------------------

test('reads the content type whichever case the header arrives in', () => {
  assert.equal(contentTypeOf({ headers: { 'content-type': 'application/json' } }), 'application/json');
  assert.equal(contentTypeOf({ headers: { 'Content-Type': 'text/html' } }), 'text/html');
  assert.equal(contentTypeOf({ headers: {} }), null);
  assert.equal(contentTypeOf({}), null);
  assert.equal(contentTypeOf({ headers: null }), null);
});

test('the error says this is a routing fault, not missing data', () => {
  const error = spaFallbackError('/minor-inspection/review');
  assert.match(error.message, /never reached the backend/);
  assert.match(error.message, /routing\/deployment fault, not missing data/);
  assert.match(error.message, /\/minor-inspection\/review/);
});

test('the error is still useful without a path', () => {
  assert.equal(spaFallbackError(undefined).message, SPA_FALLBACK_MESSAGE);
  assert.equal(spaFallbackError(null).message, SPA_FALLBACK_MESSAGE);
});

// -----------------------------------------------------------------------------------------------
// The consequence for the page: a rejected response reaches the catch, so the Minor tab now says
// the load FAILED rather than claiming there is no work (see minorReview.showsEmptyState).
// -----------------------------------------------------------------------------------------------

test('an SPA-fallback response can no longer read as an empty visit list', () => {
  const response = { status: 304, contentType: 'text/html', data: INDEX_HTML };
  assert.equal(isSpaFallbackResponse(response), true);
  // What the old code did with it, for the record: HTML in, "no work" out.
  const asOldCodeRead = (response.data as unknown as { visits?: unknown[] })?.visits ?? [];
  assert.deepEqual(asOldCodeRead, []);
});
