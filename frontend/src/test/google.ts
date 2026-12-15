// Synthetic browser interfaces for the Google Identity and Picker libraries (P3-11).
import { vi } from "vitest";

export const PICKER_TOKEN = "synthetic-browser-only";
export const DRIVE_FILE = "https://www.googleapis.com/auth/drive.file";
export const MIME_TYPES = [
  "application/vnd.google-apps.document",
  "application/vnd.google-apps.spreadsheet",
  "application/vnd.google-apps.presentation",
];
export const PICK = {
  id: "proof-1",
  name: "Print proof",
  mimeType: MIME_TYPES[0],
};

export function mockGoogle(action = "picked") {
  const calls = {
    config: vi.fn(),
    app: vi.fn(),
    key: vi.fn(),
    token: vi.fn(),
    types: vi.fn(),
    dispose: vi.fn(),
  };
  class DocsView {
    setMimeTypes(value: string) {
      calls.types(value);
      return this;
    }
  }
  class PickerBuilder {
    callback?: (result: unknown) => void;
    addView() {
      return this;
    }
    enableFeature() {
      return this;
    }
    setAppId(id: string) {
      calls.app(id);
      return this;
    }
    setDeveloperKey(key: string) {
      calls.key(key);
      return this;
    }
    setOAuthToken(token: string) {
      calls.token(token);
      return this;
    }
    setCallback(callback: (result: unknown) => void) {
      this.callback = callback;
      return this;
    }
    build() {
      return {
        setVisible: (visible: boolean) => {
          if (visible) {
            this.callback?.({
              action,
              docs: [{ ...PICK, privateMetadata: PICKER_TOKEN }],
            });
          }
        },
        dispose: calls.dispose,
      };
    }
  }
  vi.stubGlobal("gapi", {
    load: (_name: string, done: (() => void) | { callback: () => void }) => {
      if (typeof done === "function") done();
      else done.callback();
    },
  });
  vi.stubGlobal("google", {
    accounts: {
      oauth2: {
        initTokenClient: (config: {
          callback: (response: unknown) => void;
        }) => {
          calls.config(config);
          return {
            requestAccessToken: () => {
              config.callback({
                access_token: PICKER_TOKEN,
                scope: DRIVE_FILE,
              });
            },
          };
        },
      },
    },
    picker: {
      PickerBuilder,
      DocsView,
      Feature: { MULTISELECT_ENABLED: "multiselect" },
      Action: { PICKED: "picked", CANCEL: "cancel" },
    },
  });
  return calls;
}
