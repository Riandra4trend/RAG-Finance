export const SETTINGS_MESSAGE = {
	KEY_STORAGE_UNAVAILABLE_TITLE: "API keys cannot be stored",
	KEY_STORAGE_UNAVAILABLE_BODY:
		"The server has no encryption secret configured. Ask the operator to configure the server's secret key and restart the backend. Keys can still be tested.",
	SAVE_BLOCKED:
		"API keys cannot be stored until the operator configures the server's secret key.",
} as const;
