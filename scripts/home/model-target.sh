# Shared by the Linux entry points and MMA-Dev.command. Never source user data.
model_file="$(dirname "${BASH_SOURCE[0]}")/../../.mma-dev/models_ssh"
if [[ -z "${MMA_MODEL_SSH:-}" && -f "$model_file" ]]; then
    MMA_MODEL_SSH=$(cat "$model_file")
fi
export MMA_MODEL_SSH="${MMA_MODEL_SSH:-mma-models}"
if ! [[ "$MMA_MODEL_SSH" =~ ^([a-zA-Z0-9_][a-zA-Z0-9_.-]*@)?[a-zA-Z0-9][a-zA-Z0-9.-]*$ ]]; then
    echo 'Укажите имя сервера или пользователя и сервер в формате user@host.' >&2
    exit 2
fi
