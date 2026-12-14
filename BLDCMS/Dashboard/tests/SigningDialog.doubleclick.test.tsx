import { fireEvent, screen, waitFor } from '@testing-library/dom';
import { act } from 'react-dom/test-utils';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { render } from './react18-render';

/**
 * A double-click on "Sign & Approve" must start ONE signing attempt. Both clicks are dispatched
 * inside a single act(), so React cannot re-render (and hide the button) between them - the
 * exact race the in-flight guard closes. No DSC token, no network: emBridge is mocked.
 */
const embridge = vi.hoisted(() => ({
  checkEmBridgeStatus: vi.fn(),
  listTokens: vi.fn(),
  listCertificates: vi.fn(),
  signHash: vi.fn()
}));
vi.mock('../src/services/embridgeClient', async () => {
  class PinIncorrectError extends Error {}
  class TokenNotConnectedError extends Error {}
  return { ...embridge, PinIncorrectError, TokenNotConnectedError };
});
vi.mock('../src/services/apiService', () => ({ apiService: { reportDscClientEvent: vi.fn(() => Promise.resolve()) } }));

import DigitalSignatureDialogV2 from '../src/pages/DigitalSignatureDialogV2';

const CERT = {
  key_id: 'k', subject: 'CN=Disposable Test Signer', issuer: 'CN=Disposable Test CA', serial_number: '01',
  thumbprint: 'aa', valid_from: '2026-01-01T00:00:00Z', valid_to: '2027-01-01T00:00:00Z', der_base64: null,
  key_store_display_name: 'TEST-TOKEN'
};

describe('Sign & Approve', () => {
  beforeEach(() => {
    embridge.checkEmBridgeStatus.mockResolvedValue({ available: true, version: '1' });
    embridge.listTokens.mockResolvedValue([{ keyStoreDisplayName: 'TEST-TOKEN' }]);
    embridge.listCertificates.mockResolvedValue([CERT]);
    embridge.signHash.mockResolvedValue('U0lHTkVE');
  });

  it('a double-click starts exactly one prepare/sign/complete', async () => {
    let releasePrepare: () => void = () => {};
    const target = {
      label: 'Disposable document',
      telemetryChecksheetId: null,
      checkEligibility: vi.fn(() => Promise.resolve()),
      prepare: vi.fn(() => new Promise((resolve) => {
        releasePrepare = () => resolve({ prepared_pdf_base64: 'UERG', document_digest_base64: 'RElH', reserved_region_start: 1, reserved_region_end: 2 });
      })),
      complete: vi.fn(() => Promise.resolve({ ok: true }))
    };
    render(<DigitalSignatureDialogV2 open checksheet={null} target={target} onClose={() => {}} onSigned={() => {}} />);

    fireEvent.click(await screen.findByRole('button', { name: 'Continue' }));
    const pin = await waitFor(() => {
      const input = document.querySelector('input[type="password"]') as HTMLInputElement | null;
      if (!input) throw new Error('no PIN field yet');
      return input;
    });
    fireEvent.change(pin, { target: { value: '1234' } });
    const sign = await screen.findByRole('button', { name: /Sign & Approve/ });

    act(() => {                       // two clicks, no re-render in between
      sign.click();
      sign.click();
    });
    await act(async () => { releasePrepare(); });
    await waitFor(() => expect(target.complete).toHaveBeenCalled());
    expect(target.prepare).toHaveBeenCalledTimes(1);
    expect(embridge.signHash).toHaveBeenCalledTimes(1);
    expect(target.complete).toHaveBeenCalledTimes(1);
  });
});
