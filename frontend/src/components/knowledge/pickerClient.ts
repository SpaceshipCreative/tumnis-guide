// Browser-only Google APIs. The OAuth response lives only in the callback that
// builds Picker. Application state and requests carry just the approved metadata.
import type { GoogleFileIn, GoogleSourcesOut } from "../../api/types.gen";
import { zGoogleFileIn } from "../../api/zod.gen";

const DRIVE_FILE = "https://www.googleapis.com/auth/drive.file";
const FILE_TYPES = {
  document: {
    name: "Google Doc",
    mimeType: "application/vnd.google-apps.document",
  },
  spreadsheets: {
    name: "Google Sheet",
    mimeType: "application/vnd.google-apps.spreadsheet",
  },
  presentation: {
    name: "Google Slides",
    mimeType: "application/vnd.google-apps.presentation",
  },
} as const;
const MIME_TYPES = Object.values(FILE_TYPES).map((file) => file.mimeType);

// Parse the pasted path before URL normalization. Do not fetch a user-supplied
// URL or send its query, fragment or sharing parameters to Tumnis.
export function authorizedFile(value: string): GoogleFileIn | undefined {
  const match =
    /^https:\/\/docs\.google\.com\/(document|spreadsheets|presentation)\/d\/([A-Za-z0-9_-]{1,256})(?:\/(?:edit|view|preview|present))?\/?(?:[?#]\S*)?$/.exec(
      value.trim(),
    );
  if (!match?.[2]) return;
  const kind = match[1] as keyof typeof FILE_TYPES;
  return { id: match[2], ...FILE_TYPES[kind] };
}

interface PickerDialog {
  setVisible: (visible: boolean) => void;
  dispose: () => void;
}

interface PickerBuilder {
  addView: (view: DocsView) => PickerBuilder;
  enableFeature: (feature: string) => PickerBuilder;
  setOAuthToken: (token: string) => PickerBuilder;
  setDeveloperKey: (key: string) => PickerBuilder;
  setAppId: (id: string) => PickerBuilder;
  setCallback: (
    callback: (result: { action: string; docs?: unknown[] }) => void,
  ) => PickerBuilder;
  build: () => PickerDialog;
}

interface DocsView {
  setMimeTypes: (types: string) => DocsView;
}

interface GoogleLibraries {
  accounts: {
    oauth2: {
      initTokenClient(options: {
        client_id: string;
        login_hint: string;
        scope: string;
        include_granted_scopes: boolean;
        prompt: string;
        callback: (result: {
          access_token?: string;
          error?: string;
          scope?: string;
        }) => void;
        error_callback: () => void;
      }): { requestAccessToken: () => void };
    };
  };
  picker: {
    PickerBuilder: new () => PickerBuilder;
    DocsView: new () => DocsView;
    Feature: { MULTISELECT_ENABLED: string };
    Action: { PICKED: string; CANCEL: string };
  };
}

type GoogleWindow = Window & {
  google?: GoogleLibraries;
  gapi?: {
    load: (
      name: string,
      options: {
        callback: () => void;
        onerror: () => void;
        timeout: number;
        ontimeout: () => void;
      },
    ) => void;
  };
};

export function preparePicker(): Promise<GoogleLibraries> {
  const host = window as GoogleWindow;
  return new Promise((resolve, reject) => {
    const fail = () => {
      reject(new Error("Google Picker is unavailable."));
    };
    if (!host.gapi) {
      fail();
      return;
    }
    host.gapi.load("picker", {
      callback: () => {
        if (!host.google?.picker) {
          fail();
          return;
        }
        resolve(host.google);
      },
      onerror: fail,
      timeout: 15000,
      ontimeout: fail,
    });
  });
}

// Request from a button click. Awaiting a script load here could lose user
// activation before Google's popup opens.
export function chooseGoogleFiles(
  { accounts, picker }: GoogleLibraries,
  { client_id, picker_api_key, project_number }: GoogleSourcesOut,
  email: string,
): Promise<GoogleFileIn[]> {
  return new Promise((resolve, reject) => {
    const fail = () => {
      reject(new Error("Google could not open the file picker."));
    };
    const client = accounts.oauth2.initTokenClient({
      client_id,
      login_hint: email,
      prompt: "",
      scope: DRIVE_FILE,
      include_granted_scopes: false,
      error_callback: fail,
      callback: ({ access_token, error, scope }) => {
        if (error || !access_token || !scope?.split(" ").includes(DRIVE_FILE)) {
          fail();
          return;
        }
        try {
          const view = new picker.DocsView().setMimeTypes(MIME_TYPES.join(","));
          const dialog = new picker.PickerBuilder()
            .addView(view)
            .enableFeature(picker.Feature.MULTISELECT_ENABLED)
            .setOAuthToken(access_token)
            .setDeveloperKey(picker_api_key)
            .setAppId(project_number)
            .setCallback(({ action, docs }) => {
              if (action === picker.Action.CANCEL) {
                dialog.dispose();
                resolve([]);
              } else if (action === picker.Action.PICKED) {
                dialog.dispose();
                const files = docs?.flatMap((item) => {
                  const file = zGoogleFileIn.safeParse(item);
                  return file.success && MIME_TYPES.includes(file.data.mimeType)
                    ? [file.data]
                    : [];
                });
                if (!files?.length) {
                  fail();
                  return;
                }
                resolve(files);
              }
            })
            .build();
          dialog.setVisible(true);
        } catch {
          fail();
        }
      },
    });
    client.requestAccessToken();
  });
}
