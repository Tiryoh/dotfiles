.PHONY: all prezto vim nvim deinvim bash tmux git pyenv zsh_completion skills claude-skills agent-skills opencode herdr

.DEFAULT_GOAL := help

help:
	@echo "@Tiryoh's dotfiles installer"
	@echo "Usage: Make [target]"
	@echo "target:"
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-30s\033[0m %s\n", $$1, $$2}'

prezto: ## install prezto from https://github.com/Tiryoh/prezto
	zsh ./etc/init/install_prezto.sh

vim: ## install vimrc without dein.vim
	/bin/bash ./etc/init/backup_vim.sh
	ln -s ${PWD}/vim ${HOME}/.vim
	ln -s ${PWD}/vimrc ${HOME}/.vimrc
	mkdir ${HOME}/.vim/swap
	mkdir ${HOME}/.vim/backup
	mkdir ${HOME}/.vim/dict

nvim: ## install Neovim settings
	mkdir -p ${HOME}/.config
	@if [ -L ${HOME}/.config/nvim ] && [ "$$(readlink -f ${HOME}/.config/nvim)" = "$(CURDIR)/config/nvim" ]; then \
		echo "skip: nvim (already linked)"; \
	else \
		if [ -e ${HOME}/.config/nvim ] || [ -L ${HOME}/.config/nvim ]; then \
			mv ${HOME}/.config/nvim ${HOME}/.config/nvim.$$(date +%Y%m%d_%H%M%S); \
		fi; \
		ln -s $(CURDIR)/config/nvim ${HOME}/.config/nvim; \
		echo "linked: nvim"; \
	fi

deinvim: ## install dein.vim (vimrc settings required)
	/bin/bash ./etc/init/install_deinvim.sh

_install_deinvim: ## setup dein.vim from installed files
	/bin/bash -c 'vim -c ":silent! call dein#install() | :q"'

bash: ## install bashrc
	/bin/bash ./etc/init/backup_bash.sh
	ln -s ${PWD}/inputrc ${HOME}/.inputrc
	ln -s ${PWD}/bashrc ${HOME}/.bashrc
	ln -s ${PWD}/bash_profile ${HOME}/.bash_profile
	ln -s ${PWD}/bash_completion ${HOME}/.bash_completion

tmux: ## install tmux settings
	ln -s ${PWD}/tmux.conf ${HOME}/.tmux.conf

git: ## install gitconfig
	ln -s ${PWD}/gitconfig ${HOME}/.gitconfig

pyenv: ## install pyenv
	git clone https://github.com/yyuu/pyenv.git ${HOME}/.pyenv
	git clone https://github.com/pyenv/pyenv-virtualenv.git ${HOME}/.pyenv/plugins/pyenv-virtualenv

zsh_completion: ## install zsh_completion
	@echo "Moved to https://github.com/Tiryoh/prezto/tree/master/modules/completion/opt"

OPENCODE_AGENTS_SRC := $(wildcard ${PWD}/config/opencode/agents/*.md)
OPENCODE_PROMPTS_SRC := $(wildcard ${PWD}/config/opencode/prompts/*)
SKILLS_SRC := $(wildcard ${PWD}/skills/*)
AGENT_SKILLS_DST_DIR := ${HOME}/.agents/skills
CLAUDE_SKILLS_SRC := $(wildcard ${PWD}/skills/*)
CLAUDE_SKILLS_DST_DIR := $(if $(wildcard ${HOME}/.claude/),${HOME}/.claude/skills,${HOME}/.config/claude/skills)

# Symlink each skill directory individually instead of the parent skills/ directory.
# Symlinking the parent directory causes Claude Code to fail to load skills.
# Keep per-skill NOTICE files with the installed skills for third-party attributions.
# See: https://github.com/anthropics/claude-code/issues/25367
skills: claude-skills agent-skills ## install custom skills

claude-skills: ## install Claude Code custom skills
	mkdir -p $(CLAUDE_SKILLS_DST_DIR)
	@for skill in $(SKILLS_SRC); do \
		name=$$(basename $$skill); \
		if [ -L "$(CLAUDE_SKILLS_DST_DIR)/$$name" ]; then \
			echo "skip: $$name (already linked)"; \
		else \
			ln -s $$skill $(CLAUDE_SKILLS_DST_DIR)/$$name && echo "linked: $$name"; \
		fi; \
	done

agent-skills: ## install agent custom skills
	mkdir -p $(AGENT_SKILLS_DST_DIR)
	@for skill in $(SKILLS_SRC); do \
		name=$$(basename $$skill); \
		if [ -L "$(AGENT_SKILLS_DST_DIR)/$$name" ]; then \
			echo "skip: $$name (already linked)"; \
		else \
			ln -s $$skill $(AGENT_SKILLS_DST_DIR)/$$name && echo "linked: $$name"; \
		fi; \
	done

opencode: ## install OpenCode settings
	mkdir -p ${HOME}/.config/opencode/agents ${HOME}/.config/opencode/prompts
	ln -sfnT ${PWD}/config/opencode/opencode.json ${HOME}/.config/opencode/opencode.json
	@for agent in $(OPENCODE_AGENTS_SRC); do \
		name=$$(basename $$agent); \
		ln -sfnT $$agent ${HOME}/.config/opencode/agents/$$name; \
		echo "linked: agents/$$name"; \
	done
	@for prompt in $(OPENCODE_PROMPTS_SRC); do \
		name=$$(basename $$prompt); \
		ln -sfnT $$prompt ${HOME}/.config/opencode/prompts/$$name; \
		echo "linked: prompts/$$name"; \
	done

HERDR_LINKS := config/herdr/config.toml:${HOME}/.config/herdr/config.toml config/herdr/herdr-find:${HOME}/.local/bin/herdr-find

herdr: ## install herdr TUI settings and herdr-find
	mkdir -p ${HOME}/.config/herdr ${HOME}/.local/bin
	@for pair in $(HERDR_LINKS); do \
		src=$(CURDIR)/$${pair%%:*}; dst=$${pair#*:}; \
		if [ -L "$$dst" ] && [ "$$(readlink -f "$$dst")" = "$$src" ]; then \
			echo "skip: $$dst (already linked)"; \
		else \
			if [ -e "$$dst" ] || [ -L "$$dst" ]; then \
				mv "$$dst" "$$dst.$$(date +%Y%m%d_%H%M%S)"; \
			fi; \
			ln -s "$$src" "$$dst"; \
			echo "linked: $$dst"; \
		fi; \
	done

yazi:
	ln -s ${PWD}/config/yazi ${HOME}/.config/yazi
	cd ${HOME}/.config/yazi
	ya pkg install
	ya pkg upgrade
