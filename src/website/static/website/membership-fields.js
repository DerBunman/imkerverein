// Progressive enhancement only. Server-side forms and services remain authoritative.
for (const form of document.querySelectorAll("form[data-membership-fields]")) {
  const person = form.querySelector('[name="person_kind"]');
  const admission = form.querySelector("[data-admission-fields]");
  const beekeeping = form.querySelector('[name="beekeeping"]');
  const conditional = [...form.querySelectorAll("[data-person-kinds], [data-beekeeping-kinds]")];
  const initiallyDisabled = new Map(
    conditional.flatMap(group => [...group.querySelectorAll("input, select, textarea")]
      .map(control => [control, control.disabled]))
  );

  function update() {
    const approved = !admission || form.querySelector('[name="outcome"]:checked')?.value === "approved";
    if (admission) {
      admission.hidden = !approved;
      admission.disabled = !approved;
    }
    for (const group of conditional) {
      const visible = approved && (group.dataset.personKinds
        ? group.dataset.personKinds.split(" ").includes(person?.value)
        : group.dataset.beekeepingKinds.split(" ").includes(beekeeping?.value));
      group.hidden = !visible;
      for (const control of group.querySelectorAll("input, select, textarea")) {
        control.disabled = !visible || initiallyDisabled.get(control);
      }
    }
    const help = form.querySelector("[data-representation-help]");
    if (help && person) {
      help.textContent = person.value === "minor"
        ? "Zustimmung der gesetzlichen Vertreter nachweisen."
        : "Vertretungsberechtigung für die juristische Person nachweisen.";
    }
  }

  form.addEventListener("change", update);
  update();
}
