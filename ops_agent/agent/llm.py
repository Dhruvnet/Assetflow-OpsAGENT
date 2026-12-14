def get_llm(config, env):
    backend = config["backend"]
    model = config["models"][backend]
    if backend == "hosted":
        if not env.groq_api_key:
            raise SystemExit("GROQ_API_KEY is not set in .env")
        from langchain_groq import ChatGroq

        return ChatGroq(
            model=model,
            temperature=config["temperature"],
            api_key=env.groq_api_key.strip(),
            reasoning_effort=config.get("reasoning_effort"),
        )
    # shortcut: only the hosted backend until B16 adds Ollama.
    raise NotImplementedError(f"Backend {backend!r} arrives in B16.")