# Arco Unbound Display Firmware License

Version 1.0, 2026-11-26. Written for a free community firmware distribution under German
and EU law.

Copyright (C) 2026 solutionphil. All rights reserved except as expressly granted below.

## 0. Definitions and scope

"Display Firmware" means the compiled panel firmware files (`*.tft`) expressly
published under this license by the Arco Unbound project, including the graphics,
fonts, page layouts and on-panel program code they contain, subject to Section 5.

"You" means the natural or legal person exercising rights under this license.
"Licensor" means solutionphil, the maintainer of the Arco Unbound project
(<https://github.com/solutionphil/arco-unbound>), to the extent that solutionphil
owns or is authorized to license the relevant rights.

This license applies only to the Display Firmware. Original Arco Unbound project
material is licensed under AGPL-3.0 where so designated. Third-party components,
including Debian packages, Klipper and other software distributed or used with
the Display Firmware, retain their respective licenses. In particular, this
license does not govern the host-side `arcoscreen` software or the public display
interface description and its generator; their applicable licenses govern them.

The permissions below are available subject to the terms of this license.
Nothing here restricts acts that do not require the Licensor's permission under
applicable law. A distributor must make this license available to recipients
before installation and provide it with every redistributed copy.

## 1. Grant of rights

The Licensor grants You a worldwide, royalty-free, non-exclusive license to:

1. **Use.** Download, store, copy, install and run the Display Firmware on Phrozen
   Arco printers and other printers equipped with compatible touch panels, together
   with Arco Unbound or other software. Use on Your own devices is permitted for
   private or commercial purposes; a business may use it on the printers it owns
   or operates, and its employees may install it there on its behalf. Only
   commercial redistribution is not permitted (Section 2.3).
2. **Back up and recover.** Make copies reasonably necessary for authorized
   installation, backup, maintenance and recovery.
3. **Redistribute unchanged and non-commercially.** Copy and redistribute complete,
   unmodified copies of the Display Firmware, on their own or in a disk image or
   software package, subject to Section 2.3. Each copy must be accompanied by a
   complete, unaltered copy of this license and the applicable copyright notices,
   third-party notices and third-party license texts.

Lossless compression, archive packaging and transport encoding are permitted if
the original firmware file is recovered unchanged before flashing. Changes to
settings and runtime data through the firmware's intended functions are permitted.

Each recipient receives the permissions in this license directly from the
Licensor, subject to its terms. Redistribution does not permit You to sublicense
the firmware under different terms or restrict the permissions granted here.

## 2. Restrictions

Except as expressly permitted by this license, by a third-party license under
Section 5, or by applicable law as described in Section 3, You may not:

1. Modify, translate or adapt the Display Firmware, or distribute modified copies.
2. Extract, separately distribute or reuse elsewhere any protected program code,
   graphics, fonts, page layouts or other protected contents of the Display Firmware.
3. Redistribute the Display Firmware commercially. This includes selling or renting
   copies; distributing it as part of a sold or rented device, paid disk image,
   paid software package or subscription; and installing or supplying it as part of
   a paid installation, integration, maintenance or other service. Making the
   Display Firmware available only in return for a purchase, payment, subscription
   or other consideration is also excluded. Offering it for free download on a
   website, forum or channel that also carries advertising or offers other products
   is not commercial redistribution in itself, as long as the download is not tied
   to such consideration.
   A distributor may recover only its actual, reasonable cost of a physical storage
   medium and postage, without profit, labor charges or a firmware license fee.
   A paid repair, maintenance or IT service may install, reinstall or restore, at
   the device owner's request, a copy that the owner obtained under this license
   or that the device already carried, if no separate charge is made for the
   Display Firmware and the required notices remain available to the owner.
   Private transfers of a used device with a previously lawfully installed copy
   are permitted if no separate payment is requested for the firmware, the transfer
   is not made in the course of a business, and the required notices accompany it.
   Mandatory statutory rights, including any applicable exhaustion of rights,
   remain unaffected.
4. Remove, obscure or alter copyright, licensing or authorship notices embedded
   in or accompanying the Display Firmware.

These restrictions apply only to the Display Firmware. They do not restrict
commercial use, modification or redistribution of separately licensed AGPL, GPL
or other components when those components are distributed without the Display
Firmware, or otherwise in compliance with their own licenses.

## 3. Mandatory statutory rights and independent implementations

Nothing in this license excludes or limits rights that cannot lawfully be excluded
or limited by agreement. Where the applicable statutory conditions are satisfied,
this includes necessary backup copies; observing, studying or testing the
functioning of a program during authorized use; and reproduction or decompilation
indispensable to obtain information necessary for interoperability of an
independently created program. The relevant statutory conditions and limits apply,
including Sections 69d, 69e and 69g UrhG, Article 6 of Directive 2009/24/EC and
equivalent mandatory provisions of other applicable laws.

This license does not restrict lawful development, use or distribution of an
independently created replacement firmware or host implementation. It does not
grant permission to copy protected code or assets beyond permissions otherwise
available under this license, a third-party license or applicable law.

## 4. Reservation of rights; names and trademarks

Rights not expressly granted are reserved. This is a proprietary binary
redistribution license, not an open-source license. No general right to receive
or publish the private HMI project, editable graphics or private build tools is
granted, subject always to Sections 3, 5 and 6.

You may reproduce the notices required by this license, retain and display names
and logos embedded in the unmodified firmware during authorized use, and identify
the firmware and its compatibility accurately. No broader trademark license or
permission to imply endorsement is granted. Statutory rights to refer to names
and marks remain unaffected.

"Phrozen", "Arco" and other third-party names are used descriptively. Arco Unbound
is an independent community project and is not developed, sponsored, endorsed or
supported by Phrozen or ThroughTek.

## 5. Third-party components

Third-party components contained in the Display Firmware, including font software,
retain their respective licenses. See the accompanying `THIRD-PARTY-NOTICES.md`
and the applicable license texts.

This license does not replace or restrict permissions granted by those licenses.
Where a third-party license permits extraction, modification, commercial
redistribution or separate reuse of a component, those permissions prevail for
that component, subject to its own license conditions. This does not extend those
permissions to the Licensor's other code or assets.

## 6. Architecture and relationship to separately licensed software

The Display Firmware executes on the touch panel's processor. The host communicates
with it over a serial interface using display commands, values, queries and
user-interface events. The host may also transfer a compiled firmware file to the
panel for flashing. The public `display-interface/` documentation describes the
interface; the editable interface description and the host-side generator are
provided separately from the private HMI project and graphics sources.

This license itself grants no entitlement to obtain those private project files
or sources. Rights and obligations arising under applicable law or other
applicable licenses, including the GPL and AGPL, remain unaffected. This license
does not create an exception to, or override any requirement of, those licenses.

The restrictions here apply only to the Display Firmware and do not limit rights
in separately licensed software. Anyone redistributing that software must comply
with its own license, including applicable source-code and installation-information
requirements. The architectural description above does not itself determine the
legal scope of another license.

## 7. Defects, availability and support

The Licensor provides the Display Firmware and these permissions without a license
fee. Unless separately agreed, no contractual commitment is made to provide
support, maintenance, updates, continued availability, or compatibility with
future hardware or software. No guarantee of particular characteristics or
uninterrupted or defect-free operation is assumed.

To the extent legally permitted, liability for defects is excluded. This exclusion
does not apply to fraudulently concealed defects, an expressly assumed guarantee,
damages for which liability remains under Section 8, or other mandatory rights.

Flashing firmware can render a device temporarily or permanently unusable. This
notice does not exclude liability that cannot lawfully be excluded. Nothing here
limits separate statutory rights against a device seller or service provider.

## 8. Limitation of liability

The Licensor is liable without limitation for intent and gross negligence; for
culpably caused injury to life, body or health; under an expressly assumed
guarantee to the extent of that guarantee; under the German Product Liability Act
(Produkthaftungsgesetz) where applicable; and in any other case of mandatory
statutory liability.

Subject to the preceding paragraph, liability for slight negligence is excluded,
except for breach of a material contractual obligation. In that case liability
is limited to the foreseeable damage typical of this contractual relationship.
A material contractual obligation is one whose fulfillment makes proper
performance of the agreement possible and on whose performance the other party
may ordinarily rely.

These provisions do not create a claim or increase liability where applicable
law provides a more favorable liability standard for the Licensor, including any
applicable statutory privilege for a gratuitous grant. To the extent legally
permitted, the same exclusions and limitations apply to the Licensor's legal
representatives and persons engaged to perform the Licensor's obligations.

## 9. Duration and termination

Permissions for a version already lawfully received are not revocable merely
because the Licensor changes the license for future versions or stops distributing
the firmware.

If You materially breach this license, the Licensor may terminate Your permission
to make further installations or redistribute copies if You do not remedy the
breach within 30 days after receipt of a notice identifying the breach and
requesting a remedy. Mandatory rights to terminate for good cause remain unaffected.
This remedy period does not authorize acts outside the permissions granted by
this license, including commercial redistribution or unauthorized modification.

After termination, You must cease further redistribution and new installations.
You may continue using copies lawfully installed before termination, including
necessary backup and recovery copies for those installations. Termination does
not affect permissions already received by other recipients who comply with this
license. Sections 2 through 8, 10 and 11 continue to apply as relevant.

## 10. Governing law

This license is governed by the substantive laws of the Federal Republic of
Germany. The United Nations Convention on Contracts for the International Sale
of Goods (CISG) does not apply.

If You are a consumer, this choice of law does not deprive You of protection under
mandatory provisions of the law that would apply without this choice, including,
where applicable, the law of the country of Your habitual residence. Other
overriding mandatory provisions remain unaffected. No exclusive place of
jurisdiction is agreed; mandatory rights concerning competent courts are preserved.

## 11. Invalid provisions

The consequences of an invalid provision, or a provision that does not become
part of the agreement, are determined by applicable law. Where Section 306 BGB
applies, the remainder of the agreement continues subject to that section, and
statutory provisions take the place of invalid terms. An invalid term is not
automatically replaced by its broadest legally permissible version.
