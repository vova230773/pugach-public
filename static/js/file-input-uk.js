(function () {
    if (window.fileInputUkInitialized) return;
    window.fileInputUkInitialized = true;

    const emptyText = "Файл не вибрано";
    const buttonText = "Обрати файл";
    const disabledText = "Вибір недоступний";

    function ensureId(input) {
        if (input.id) return input.id;
        input.id = "file-input-uk-" + Math.random().toString(36).slice(2);
        return input.id;
    }

    function selectedText(input) {
        const files = input.files || [];
        if (!files.length) return emptyText;
        if (files.length === 1) return files[0].name;
        return "Вибрано файлів: " + files.length;
    }

    function update(wrapper) {
        const input = wrapper.querySelector("input[type='file']");
        const button = wrapper.querySelector(".file-input-uk__button");
        const label = wrapper.querySelector(".file-input-uk__label");
        if (!input || !button || !label) return;
        wrapper.classList.toggle("is-disabled", input.disabled);
        button.textContent = input.disabled ? disabledText : buttonText;
        label.textContent = selectedText(input);
    }

    function enhance(input) {
        if (!input || input.dataset.fileInputUkReady === "1") return;
        input.dataset.fileInputUkReady = "1";

        const inputId = ensureId(input);
        const wrapper = document.createElement("div");
        wrapper.className = "file-input-uk";

        const button = document.createElement("label");
        button.className = "file-input-uk__button";
        button.htmlFor = inputId;

        const label = document.createElement("span");
        label.className = "file-input-uk__label";
        label.setAttribute("aria-live", "polite");

        input.classList.add("visually-hidden");
        input.parentNode.insertBefore(wrapper, input);
        wrapper.appendChild(input);
        wrapper.appendChild(button);
        wrapper.appendChild(label);
        update(wrapper);
    }

    function enhanceAll(scope) {
        (scope || document).querySelectorAll("input[type='file']").forEach(enhance);
    }

    document.addEventListener("change", function (event) {
        if (!event.target.matches("input[type='file']")) return;
        const wrapper = event.target.closest(".file-input-uk");
        if (wrapper) update(wrapper);
    });

    document.addEventListener("DOMContentLoaded", function () {
        enhanceAll(document);
        new MutationObserver(function (mutations) {
            mutations.forEach(function (mutation) {
                mutation.addedNodes.forEach(function (node) {
                    if (node.nodeType === Node.ELEMENT_NODE) enhanceAll(node);
                });
            });
        }).observe(document.body, { childList: true, subtree: true });
    });
})();
